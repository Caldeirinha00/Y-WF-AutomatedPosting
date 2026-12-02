"""Unit tests for SQLite State Machine and persistence."""

import tempfile
from pathlib import Path
import pytest
from src.state import StateManager, VideoState, ClipState


@pytest.fixture
def state_mgr():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test_state.db"
        yield StateManager(db_path)


def test_init_db(state_mgr):
    stats = state_mgr.get_pipeline_stats()
    assert stats["total_videos"] == 0
    assert stats["total_clips"] == 0


def test_add_video_idempotence(state_mgr):
    # First insert succeeds
    added = state_mgr.add_video("vid_001", "Ep 1: Deep Dive", "channel_123")
    assert added is True

    # Duplicate insert is ignored gracefully
    added_again = state_mgr.add_video("vid_001", "Ep 1: Deep Dive", "channel_123")
    assert added_again is False

    vid = state_mgr.get_video("vid_001")
    assert vid is not None
    assert vid["title"] == "Ep 1: Deep Dive"
    assert vid["status"] == VideoState.DETECTED.value


def test_video_queue_order(state_mgr):
    state_mgr.add_video("vid_old", "Older Video", "ch", published_at="2026-01-01T10:00:00Z")
    state_mgr.add_video("vid_new", "Newer Video", "ch", published_at="2026-02-01T10:00:00Z")

    next_vid = state_mgr.get_next_pending_video()
    assert next_vid["id"] == "vid_old"

    # Mark old video as COMPLETE, next pending should be the newer one
    state_mgr.update_video_status("vid_old", VideoState.COMPLETE)
    next_vid2 = state_mgr.get_next_pending_video()
    assert next_vid2["id"] == "vid_new"


def test_save_and_retrieve_clips(state_mgr):
    state_mgr.add_video("vid_001", "Ep 1", "ch")
    clips_data = [
        {"start": 10.0, "end": 45.0, "hook": "The biggest secret revealed", "score": 0.95},
        {"start": 60.0, "end": 95.0, "hook": "Why everyone gets this wrong", "score": 0.88},
    ]
    state_mgr.save_clips("vid_001", clips_data)

    clips = state_mgr.get_clips_for_video("vid_001")
    assert len(clips) == 2
    assert clips[0]["id"] == "vid_001_part_1"
    assert clips[0]["part_number"] == 1
    assert clips[0]["total_parts"] == 2
    assert clips[0]["status"] == ClipState.PLANNED.value
    assert clips[1]["part_number"] == 2


def test_clip_lifecycle_and_approval(state_mgr):
    state_mgr.add_video("vid_001", "Ep 1", "ch")
    clips_data = [
        {"start": 0.0, "end": 30.0, "hook": "Part 1 hook", "score": 1.0},
        {"start": 30.0, "end": 60.0, "hook": "Part 2 hook", "score": 0.9},
    ]
    state_mgr.save_clips("vid_001", clips_data)

    # Move clips to RENDERED
    state_mgr.update_clip_status("vid_001_part_1", ClipState.RENDERED, render_path="/data/c1.mp4")
    state_mgr.update_clip_status("vid_001_part_2", ClipState.RENDERED, render_path="/data/c2.mp4")

    unapproved = state_mgr.get_unapproved_clips()
    assert len(unapproved) == 2

    # Approve part 1
    ok = state_mgr.approve_clip("vid_001_part_1")
    assert ok is True
    clip1 = state_mgr.get_clip("vid_001_part_1")
    assert clip1["status"] == ClipState.APPROVED.value

    # Approve remaining with approve_all_clips_for_video
    count = state_mgr.approve_all_clips_for_video("vid_001")
    assert count == 1
    clip2 = state_mgr.get_clip("vid_001_part_2")
    assert clip2["status"] == ClipState.APPROVED.value


def test_uploading_and_video_completion(state_mgr):
    state_mgr.add_video("vid_001", "Ep 1", "ch")
    clips_data = [
        {"start": 0.0, "end": 30.0, "hook": "Hook", "score": 1.0},
    ]
    state_mgr.save_clips("vid_001", clips_data)

    # Transition to UPLOADING (as required for idempotency)
    state_mgr.update_clip_status("vid_001_part_1", ClipState.UPLOADING)
    clip = state_mgr.get_clip("vid_001_part_1")
    assert clip["status"] == ClipState.UPLOADING.value

    # Video is not yet complete
    completed = state_mgr.check_and_update_video_completion("vid_001")
    assert completed is False

    # Mark clip PUBLISHED with YouTube ID
    state_mgr.update_clip_status(
        "vid_001_part_1",
        ClipState.PUBLISHED,
        youtube_id="yt_short_123",
        published_at="2026-02-01T12:00:00Z",
    )

    completed = state_mgr.check_and_update_video_completion("vid_001")
    assert completed is True
    assert state_mgr.get_video("vid_001")["status"] == VideoState.COMPLETE.value

    # Verify remote IDs collection for nuke
    remote_ids = state_mgr.get_published_youtube_ids()
    assert remote_ids == ["yt_short_123"]
