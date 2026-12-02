"""End-to-end integration test of the pipeline in DRY_RUN mode."""

import subprocess
import tempfile
from pathlib import Path
import pytest
from src.downloader import VideoDownloader, compute_file_sha256, get_ffmpeg_bin, probe_video_duration
from src.planner import ClipPlanner
from src.publisher import YouTubePublisher
from src.renderer import VideoRenderer
from src.segmenter import VideoSegmenter
from src.state import ClipState, StateManager, VideoState
from src.transcriber import VideoTranscriber


def generate_synthetic_video(output_mp4: Path, duration_sec: int = 85) -> Path:
    """Generates a synthetic MP4 video using ffmpeg test sources."""
    ffmpeg_bin = get_ffmpeg_bin()
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f", "lavfi",
        "-i", f"testsrc=duration={duration_sec}:size=320x180:rate=20",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={duration_sec}",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-c:a", "aac",
        "-shortest",
        str(output_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return output_mp4


def test_full_pipeline_dry_run():
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_path = tmp_path / "state.db"
        work_dir = tmp_path / "work"
        output_dir = tmp_path / "output"
        models_dir = tmp_path / "models"
        secrets_dir = tmp_path / "secrets"

        for p in (work_dir, output_dir, models_dir, secrets_dir):
            p.mkdir(parents=True, exist_ok=True)

        # 1. Create synthetic source video
        source_video = tmp_path / "sample_source.mp4"
        generate_synthetic_video(source_video, duration_sec=85)
        assert source_video.is_file()

        state_mgr = StateManager(db_path)
        downloader = VideoDownloader(work_dir, state_mgr)
        transcriber = VideoTranscriber(models_dir, "small", state_mgr)
        segmenter = VideoSegmenter()
        planner = ClipPlanner(api_key=None)  # Uses deterministic mock plan
        renderer = VideoRenderer(output_dir, state_mgr)
        publisher = YouTubePublisher(secrets_dir, state_mgr, dry_run=True)

        video_id = "test_vid_001"

        # Step 1: Detect video
        added = state_mgr.add_video(video_id, "Synthetic Test Episode", "channel_test")
        assert added is True

        # Step 2: Download / Ingest video
        file_path, file_hash, duration = downloader.download(video_id, custom_local_file=source_video)
        assert Path(file_path).is_file()
        assert duration >= 45.0
        assert state_mgr.get_video(video_id)["status"] == VideoState.DOWNLOADED.value

        # Step 3: Transcribe
        transcript = transcriber.transcribe(video_id, Path(file_path))
        assert "words" in transcript
        assert state_mgr.get_video(video_id)["status"] == VideoState.TRANSCRIBED.value

        # Step 4: Segment & Plan
        scene_cuts = segmenter.analyze(Path(file_path))
        planned_clips = planner.plan_clips(transcript["text"], scene_cuts)
        assert len(planned_clips) >= 1
        state_mgr.save_clips(video_id, planned_clips)
        state_mgr.update_video_status(video_id, VideoState.PLANNED)

        # Step 5: Render
        clips = state_mgr.get_clips_for_video(video_id)
        for clip in clips:
            rendered_path = renderer.render_clip(video_id, Path(file_path), clip, transcript["words"])
            assert rendered_path.is_file()
            # Verify duration <= 59s
            clip_dur = probe_video_duration(rendered_path)
            assert 20.0 <= clip_dur <= 59.0

        state_mgr.update_video_status(video_id, VideoState.RENDERED)

        # Step 6: Approval
        unapproved = state_mgr.get_unapproved_clips()
        assert len(unapproved) == len(clips)
        state_mgr.approve_all_clips_for_video(video_id)

        # Step 7: Publish (DRY_RUN)
        for clip in state_mgr.get_clips_for_video(video_id):
            yt_id = publisher.publish_clip(clip, state_mgr.get_video(video_id))
            assert yt_id is not None
            assert yt_id.startswith("dry_run_")

        # Step 8: Final state check
        assert state_mgr.check_and_update_video_completion(video_id) is True
        final_video = state_mgr.get_video(video_id)
        assert final_video["status"] == VideoState.COMPLETE.value

        # Step 9: Idempotency check - attempting to publish again does nothing
        for clip in state_mgr.get_clips_for_video(video_id):
            second_attempt = publisher.publish_clip(clip, final_video)
            assert second_attempt is None  # Status is already PUBLISHED


def test_dual_channel_background_render(monkeypatch):
    """Tests rendering audio from primary video + visuals from a secondary satisfying video."""
    from src.config import load_config

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_path = tmp_path / "state.db"
        output_dir = tmp_path / "output"
        output_dir.mkdir(parents=True, exist_ok=True)

        source_video = tmp_path / "primary_audio_source.mp4"
        bg_video = tmp_path / "satisfying_bg.mp4"
        generate_synthetic_video(source_video, duration_sec=30)
        # Shorter background video (12s) to also test automatic -stream_loop -1 looping
        generate_synthetic_video(bg_video, duration_sec=12)

        state_mgr = StateManager(db_path)
        state_mgr.add_video("dual_001", "Dual Channel Test", "ch_main")
        state_mgr.save_clips(
            "dual_001",
            [{"start": 2.0, "end": 24.0, "hook": "Audio from A, Visual from B", "score": 0.99}],
        )
        clip = state_mgr.get_clips_for_video("dual_001")[0]
        words = [{"word": "Dual", "start": 3.0, "end": 4.0}, {"word": "Test", "start": 4.0, "end": 5.0}]

        renderer = VideoRenderer(output_dir, state_mgr)

        # 1. Test fullscreen layout (100% bg visuals + primary audio)
        out_full = renderer.render_clip(
            "dual_001",
            source_video,
            clip,
            words,
            background_video=bg_video,
            layout="fullscreen",
        )
        assert out_full.is_file()
        assert 20.0 <= probe_video_duration(out_full) <= 25.0

        # 2. Test split layout (top main + bottom bg + primary audio)
        out_split = renderer.render_clip(
            "dual_001_split",
            source_video,
            {**clip, "id": "dual_001_split_part_1"},
            words,
            background_video=bg_video,
            layout="split",
        )
        assert out_split.is_file()
        assert 20.0 <= probe_video_duration(out_split) <= 25.0

        # 3. Verify config env overrides for background channel
        monkeypatch.setenv("BACKGROUND_CHANNEL_URL", "https://www.youtube.com/@satisfying_test")
        monkeypatch.setenv("BACKGROUND_LAYOUT", "split")
        cfg = load_config(tmp_path / "nonexistent.yaml")
        assert cfg.background_channel_url == "https://www.youtube.com/@satisfying_test"
        assert cfg.background_layout == "split"

