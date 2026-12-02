"""Unit tests for Clip Planner JSON schema validation and retry mechanisms."""

import pytest
from src.planner import ClipPlanner, PlannedClip, PlannerOutput, parse_and_validate_plan


def test_valid_plan_parsing():
    raw_json = """
    {
      "clips": [
        {"start": 10.0, "end": 40.0, "hook": "Secret revealed", "score": 0.95},
        {"start": 45.0, "end": 80.0, "hook": "Next major step", "score": 0.85}
      ]
    }
    """
    plan = parse_and_validate_plan(raw_json)
    assert len(plan.clips) == 2
    assert plan.clips[0].hook == "Secret revealed"
    assert plan.clips[0].end - plan.clips[0].start == 30.0


def test_markdown_code_block_stripping():
    raw_markdown = """```json
    {
      "clips": [
        {"start": 0.0, "end": 35.0, "hook": "Opening hook", "score": 0.9}
      ]
    }
    ```"""
    plan = parse_and_validate_plan(raw_markdown)
    assert len(plan.clips) == 1
    assert plan.clips[0].start == 0.0


def test_reject_short_clip():
    raw_json = """
    {
      "clips": [
        {"start": 10.0, "end": 22.0, "hook": "Too short", "score": 0.5}
      ]
    }
    """
    with pytest.raises(ValueError, match="must be between 20.0s and 59.0s"):
        parse_and_validate_plan(raw_json)


def test_reject_long_clip():
    raw_json = """
    {
      "clips": [
        {"start": 10.0, "end": 85.0, "hook": "Too long for shorts", "score": 0.5}
      ]
    }
    """
    with pytest.raises(ValueError, match="must be between 20.0s and 59.0s"):
        parse_and_validate_plan(raw_json)


def test_reject_non_chronological_overlap():
    raw_json = """
    {
      "clips": [
        {"start": 10.0, "end": 40.0, "hook": "Part 1", "score": 0.9},
        {"start": 30.0, "end": 65.0, "hook": "Part 2 overlapping", "score": 0.8}
      ]
    }
    """
    with pytest.raises(ValueError, match="Clips must be strictly chronological"):
        parse_and_validate_plan(raw_json)


def test_planner_retry_on_malformed_llm_output(monkeypatch):
    planner = ClipPlanner(api_key="mock_key")
    attempts = 0

    def mock_call_llm(prompt: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "This is not valid JSON at all"
        elif attempts == 2:
            return '{"clips": [{"start": 0.0, "end": 10.0, "hook": "Too short"}]}'
        else:
            return '{"clips": [{"start": 0.0, "end": 30.0, "hook": "Valid Clip", "score": 1.0}]}'

    monkeypatch.setattr(planner, "_call_llm", mock_call_llm)

    clips = planner.plan_clips("Some transcript", [0.0, 30.0])
    assert len(clips) == 1
    assert clips[0]["hook"] == "Valid Clip"
    assert attempts == 3


def test_planner_offline_mock_fallback():
    planner = ClipPlanner(api_key=None)
    clips = planner.plan_clips("Transcript", [0.0, 40.0])
    assert len(clips) >= 1
    assert clips[0]["start"] == 5.0
    assert clips[0]["end"] == 35.0
