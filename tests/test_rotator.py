"""Unit tests for API key rotator and quota failover mechanisms."""

import threading
import pytest
from src.rotator import KeyRotator, mask_key
from src.planner import ClipPlanner
from src.config import _parse_keys_list


def test_mask_key_security():
    # Never leaks full secret
    raw = "AIzaSyD-1234567890abcdef"
    masked = mask_key(raw)
    assert masked == "AIza****cdef"
    assert "1234567890" not in masked

    # Short keys
    assert mask_key("short") == "****"
    assert mask_key("") == "None"


def test_parse_keys_list():
    assert _parse_keys_list("k1, k2, k3") == ["k1", "k2", "k3"]
    assert _parse_keys_list("k1;k2\nk3") == ["k1", "k2", "k3"]
    assert _parse_keys_list(["k1", "k2"]) == ["k1", "k2"]
    assert _parse_keys_list(None) == []


def test_key_rotator_cycling():
    rotator = KeyRotator(["key_A", "key_B", "key_C"], name="Test")
    assert rotator.total_keys == 3

    assert rotator.get_current_key() == "key_A"
    assert rotator.rotate_key("Quota 1") == "key_B"
    assert rotator.get_current_key() == "key_B"
    assert rotator.rotate_key("Quota 2") == "key_C"
    assert rotator.get_current_key() == "key_C"
    # Cycles back to key_A
    assert rotator.rotate_key("Cycle") == "key_A"
    assert rotator.get_current_key() == "key_A"


def test_key_rotator_thread_safety():
    rotator = KeyRotator(["k1", "k2", "k3", "k4"], name="ThreadTest")

    def worker():
        for _ in range(50):
            rotator.rotate_key()
            k = rotator.get_current_key()
            assert k in ["k1", "k2", "k3", "k4"]

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def test_planner_rotates_on_quota_error(monkeypatch):
    keys = ["key_failing", "key_working"]
    planner = ClipPlanner(api_keys=keys)
    attempts = []

    def mock_call_llm(prompt: str) -> str:
        current_k = planner.rotator.get_current_key()
        attempts.append(current_k)
        if current_k == "key_failing":
            # Simulate Gemini 429 ResourceExhausted
            planner.rotator.rotate_key("429 ResourceExhausted")
            raise Exception("429 Quota exceeded for model")
        return '{"clips": [{"start": 0.0, "end": 30.0, "hook": "Success after rotation", "score": 1.0}]}'

    monkeypatch.setattr(planner, "_call_llm", mock_call_llm)

    clips = planner.plan_clips("Transcript", [0.0, 30.0])
    assert len(clips) == 1
    assert clips[0]["hook"] == "Success after rotation"
    assert attempts[0] == "key_failing"
    assert attempts[1] == "key_working"
