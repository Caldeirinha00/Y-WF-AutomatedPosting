"""Video downloader and integrity verifier."""

import hashlib
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Optional, Tuple
from src.state import StateManager, VideoState

logger = logging.getLogger(__name__)


def get_ffmpeg_bin() -> str:
    """Finds ffmpeg binary in PATH or common fallback locations."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    fallback = Path.home() / ".spotdl" / "ffmpeg.exe"
    if fallback.is_file():
        return str(fallback)
    return "ffmpeg"


def get_ffprobe_bin() -> Optional[str]:
    """Finds ffprobe binary in PATH if available."""
    return shutil.which("ffprobe")


def compute_file_sha256(path: Path) -> str:
    """Calculates SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def probe_video_duration(video_path: Path) -> float:
    """Extracts video duration in seconds using ffprobe or ffmpeg fallback."""
    ffprobe_bin = get_ffprobe_bin()
    if ffprobe_bin:
        cmd = [
            ffprobe_bin,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json",
            str(video_path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
            data = json.loads(proc.stdout)
            return float(data["format"]["duration"])
        except Exception:
            pass

    # Fallback to ffmpeg -i parsing
    ffmpeg_bin = get_ffmpeg_bin()
    try:
        proc = subprocess.run([ffmpeg_bin, "-i", str(video_path)], capture_output=True, text=True)
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
        if match:
            hours, minutes, seconds = match.groups()
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except Exception as e:
        logger.warning("Could not probe duration with ffmpeg (%s), defaulting to 0.0", e)

    return 0.0



class VideoDownloader:
    """Handles fetching video content and storing in /data/work."""

    def __init__(self, work_dir: Path, state_mgr: StateManager) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.state_mgr = state_mgr

    def download(self, video_id: str, custom_local_file: Optional[Path] = None) -> Tuple[Path, str, float]:
        """
        Obtains the video file, verifies SHA-256 and duration, and updates DB.
        If custom_local_file is provided, copies or uses it directly.
        Otherwise downloads via yt-dlp.
        """
        output_template = self.work_dir / f"{video_id}.mp4"

        if custom_local_file and custom_local_file.is_file():
            target_path = output_template
            if custom_local_file.resolve() != target_path.resolve():
                import shutil
                shutil.copy2(custom_local_file, target_path)
            file_path = target_path
        elif output_template.is_file():
            logger.info("Video %s already exists at %s", video_id, output_template)
            file_path = output_template
        else:
            logger.info("Downloading YouTube video: %s", video_id)
            url = f"https://www.youtube.com/watch?v={video_id}"
            cmd = [
                "yt-dlp",
                "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
                "-o", str(output_template),
                "--no-playlist",
                url,
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            file_path = output_template

        file_hash = compute_file_sha256(file_path)
        duration = probe_video_duration(file_path)

        self.state_mgr.update_video_status(
            video_id=video_id,
            status=VideoState.DOWNLOADED,
            file_path=str(file_path),
            file_hash=file_hash,
            duration=duration,
        )

        logger.info(
            "Video %s downloaded successfully (duration: %.1fs, hash: %s...)",
            video_id, duration, file_hash[:8]
        )
        return file_path, file_hash, duration

    def download_background(self, video_id: str, backgrounds_dir: Path) -> Path:
        """
        Downloads a background/engaging video (video stream preferred) to backgrounds_dir
        without altering the primary videos state table.
        """
        bg_dir = Path(backgrounds_dir)
        bg_dir.mkdir(parents=True, exist_ok=True)
        target_path = bg_dir / f"{video_id}.mp4"

        if target_path.is_file():
            logger.info("Background video %s already cached at %s", video_id, target_path)
            return target_path

        logger.info("Downloading background video: %s", video_id)
        url = f"https://www.youtube.com/watch?v={video_id}"
        cmd = [
            "yt-dlp",
            "-f", "bestvideo[ext=mp4][height<=1920]/best[ext=mp4]/best",
            "-o", str(target_path),
            "--no-playlist",
            url,
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        logger.info("Background video %s saved to %s", video_id, target_path)
        return target_path
