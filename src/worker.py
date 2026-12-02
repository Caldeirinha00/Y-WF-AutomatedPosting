"""Main autonomous worker process running inside the Docker container."""

import json
import logging
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.config import load_config, setup_logging
from src.detector import YouTubeDetector
from src.downloader import VideoDownloader
from src.planner import ClipPlanner
from src.publisher import YouTubePublisher
from src.renderer import VideoRenderer
from src.segmenter import VideoSegmenter
from src.state import ClipState, StateManager, VideoState
from src.transcriber import VideoTranscriber

setup_logging()
logger = logging.getLogger("worker")

_RUNNING = True


def _handle_sigterm(signum, frame):
    global _RUNNING
    logger.info("Termination signal (%s) received. Shutting down gracefully...", signum)
    _RUNNING = False


signal.signal(signal.SIGINT, _handle_sigterm)
signal.signal(signal.SIGTERM, _handle_sigterm)


def check_approve_json(approve_file: Path, state_mgr: StateManager) -> None:
    """Reads /data/approve.json if present to approve clips from file."""
    if not approve_file.is_file():
        return
    try:
        with open(approve_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        approved_ids: List[str] = []
        if isinstance(data, list):
            approved_ids = data
        elif isinstance(data, dict):
            approved_ids = data.get("approve", [])

        for clip_id in approved_ids:
            if state_mgr.approve_clip(clip_id):
                logger.info("Clip %s approved via %s", clip_id, approve_file.name)

        # Clear or delete the file once processed
        approve_file.unlink()
    except Exception as e:
        logger.warning("Error processing %s: %s", approve_file, e)


def _format_transcript_for_planner(transcript_data: Dict[str, Any], fallback_title: str) -> str:
    """Formats word-level timestamps into readable timestamped lines for the LLM planner."""
    words = transcript_data.get("words") or []
    if not words:
        return transcript_data.get("text") or f"Full video transcript for {fallback_title}"

    lines: List[str] = []
    chunk_size = 12
    for i in range(0, len(words), chunk_size):
        chunk = words[i : i + chunk_size]
        t_start = chunk[0].get("start", 0.0)
        t_end = chunk[-1].get("end", t_start)
        phrase = " ".join(w.get("word", "") for w in chunk).strip()
        lines.append(f"[{t_start:.1f}s - {t_end:.1f}s] {phrase}")
    return "\n".join(lines)


def resolve_background_videos(
    config,
    detector: YouTubeDetector,
    downloader: VideoDownloader,
    max_cached: int = 3,
) -> List[Path]:
    """Ensures satisfying/engaging background videos are available locally and returns their paths."""
    bg_dir = Path(config.backgrounds_dir)
    bg_dir.mkdir(parents=True, exist_ok=True)

    cached = sorted(bg_dir.glob("*.mp4"))
    if config.background_channel_url and len(cached) < max_cached:
        try:
            candidates = detector.fetch_channel_videos(config.background_channel_url, max_results=10)
            for item in candidates:
                if len(cached) >= max_cached:
                    break
                bg_id = item["id"]
                target = bg_dir / f"{bg_id}.mp4"
                if not target.is_file():
                    try:
                        downloaded = downloader.download_background(bg_id, bg_dir)
                        cached.append(downloaded)
                    except Exception as e:
                        logger.warning("Failed to download background video %s: %s", bg_id, e)
        except Exception as e:
            logger.warning("Failed to fetch background channel videos: %s", e)

    return sorted(bg_dir.glob("*.mp4"))


def run_pipeline() -> None:
    config = load_config()
    logger.info("Initializing shorts-sandbox worker...", extra={"config": config.model_dump(mode="json")})

    state_mgr = StateManager(config.db_path)
    detector = YouTubeDetector(api_keys=config.youtube_api_keys, state_mgr=state_mgr)
    downloader = VideoDownloader(config.work_dir, state_mgr)
    transcriber = VideoTranscriber(config.models_dir, config.whisper_model, state_mgr)
    segmenter = VideoSegmenter()
    planner = ClipPlanner(api_keys=config.gemini_api_keys, model=config.llm_model)
    renderer = VideoRenderer(config.output_dir, state_mgr)
    publisher = YouTubePublisher(
        config.secrets_dir, state_mgr, dry_run=config.dry_run, daily_limit=config.daily_upload_limit
    )

    approve_file = config.data_dir / "approve.json"

    # Also detect local sample files placed in /data/input/ for offline or dry-run testing
    input_dir = config.data_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    Path(config.backgrounds_dir).mkdir(parents=True, exist_ok=True)

    while _RUNNING:
        try:
            # 1. Process external file approvals if any
            check_approve_json(approve_file, state_mgr)

            # 2. Check for manual local video files in input_dir
            for local_vid in input_dir.glob("*.mp4"):
                vid_id = local_vid.stem
                if state_mgr.add_video(vid_id, f"Local: {vid_id}", "local_channel"):
                    logger.info("Registered local sample video: %s", local_vid.name)

            # 3. Poll YouTube API
            detector.check_for_new_videos(config.source_channel_url)

            # 4. Get next pending video
            video = state_mgr.get_next_pending_video()

            if not video:
                # If no video in active download/render phase, check for approved clips to publish
                unapproved = state_mgr.get_unapproved_clips()
                if not config.require_approval and unapproved:
                    for clip in unapproved:
                        state_mgr.approve_clip(clip["id"])

                logger.info("À espera de novo vídeo.")
                # Sleep in short increments to allow quick shutdown
                for _ in range(config.poll_interval_minutes * 60):
                    if not _RUNNING:
                        break
                    time.sleep(1)
                continue

            video_id = video["id"]
            status = video["status"]
            logger.info("Processing video %s (current status: %s)...", video_id, status)

            # Pipeline step execution based on current video state
            if status == VideoState.DETECTED.value:
                local_file = input_dir / f"{video_id}.mp4"
                file_path, file_hash, duration = downloader.download(
                    video_id, custom_local_file=local_file if local_file.is_file() else None
                )
                video = state_mgr.get_video(video_id)
                status = video["status"]

            if status == VideoState.DOWNLOADED.value:
                video_path = Path(video["file_path"])
                transcript_data = transcriber.transcribe(video_id, video_path)
                transcript_file = config.work_dir / f"{video_id}_transcript.json"
                transcript_file.write_text(json.dumps(transcript_data, ensure_ascii=False), encoding="utf-8")
                video = state_mgr.get_video(video_id)
                status = video["status"]

            if status == VideoState.TRANSCRIBED.value:
                video_path = Path(video["file_path"])
                scene_cuts = segmenter.analyze(video_path)
                transcript_file = config.work_dir / f"{video_id}_transcript.json"
                transcript_data = {}
                if transcript_file.is_file():
                    transcript_data = json.loads(transcript_file.read_text(encoding="utf-8"))
                transcript_text = _format_transcript_for_planner(transcript_data, video["title"])
                planned_clips = planner.plan_clips(transcript_text, scene_cuts)
                state_mgr.save_clips(video_id, planned_clips)
                state_mgr.update_video_status(video_id, VideoState.PLANNED)
                video = state_mgr.get_video(video_id)
                status = video["status"]

            if status == VideoState.PLANNED.value:
                video_path = Path(video["file_path"])
                clips = state_mgr.get_clips_for_video(video_id)
                transcript_file = config.work_dir / f"{video_id}_transcript.json"
                words: List[Dict[str, Any]] = []
                if transcript_file.is_file():
                    words = json.loads(transcript_file.read_text(encoding="utf-8")).get("words", [])

                bg_videos = resolve_background_videos(config, detector, downloader)
                for clip in clips:
                    if clip["status"] == ClipState.PLANNED.value:
                        bg_video = None
                        if bg_videos:
                            bg_video = bg_videos[(clip["part_number"] - 1) % len(bg_videos)]
                        renderer.render_clip(
                            video_id,
                            video_path,
                            clip,
                            words,
                            background_video=bg_video,
                            layout=config.background_layout,
                        )

                state_mgr.update_video_status(video_id, VideoState.RENDERED)
                video = state_mgr.get_video(video_id)
                status = video["status"]

            if status == VideoState.RENDERED.value:
                # If approval is NOT required, auto-approve
                if not config.require_approval:
                    state_mgr.approve_all_clips_for_video(video_id)

                clips = state_mgr.get_clips_for_video(video_id)
                all_approved = all(
                    c["status"] in (ClipState.APPROVED.value, ClipState.PUBLISHED.value)
                    for c in clips
                )

                if all_approved:
                    state_mgr.update_video_status(video_id, VideoState.PUBLISHING)
                    video = state_mgr.get_video(video_id)
                    status = video["status"]
                else:
                    logger.info("Video %s waiting for manual approval of rendered clips.", video_id)
                    time.sleep(5)
                    continue

            if status == VideoState.PUBLISHING.value:
                clips = state_mgr.get_clips_for_video(video_id)
                for clip in clips:
                    if clip["status"] in (ClipState.APPROVED.value, ClipState.SCHEDULED.value):
                        publisher.publish_clip(clip, video)

                if state_mgr.check_and_update_video_completion(video_id):
                    logger.info("Video %s fully published and COMPLETE.", video_id)
                    logger.info("À espera de novo vídeo.")

        except Exception as e:
            logger.error("Unhandled error in worker loop: %s", e, exc_info=True)
            time.sleep(5)

    logger.info("Worker process terminated cleanly.")


if __name__ == "__main__":
    run_pipeline()
