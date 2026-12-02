"""Visual scene segmentation (PySceneDetect) and audio silence/peak analysis (ffmpeg)."""

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import List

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


def detect_visual_scene_cuts(video_path: Path, threshold: float = 27.0) -> List[float]:
    """Detects visual scene transitions using scenedetect."""
    cut_timestamps: List[float] = []
    try:
        from scenedetect import SceneManager, open_video
        from scenedetect.detectors import ContentDetector

        video = open_video(str(video_path))
        scene_manager = SceneManager()
        scene_manager.add_detector(ContentDetector(threshold=threshold))
        scene_manager.detect_scenes(video)
        scene_list = scene_manager.get_scene_list()

        for start, end in scene_list:
            cut_timestamps.append(round(end.get_seconds(), 2))
    except (ImportError, Exception) as e:
        logger.warning("PySceneDetect not available or detection error (%s); falling back to regular intervals.", e)
    return cut_timestamps


def detect_audio_silences(video_path: Path, noise_db: float = -30.0, min_duration: float = 0.4) -> List[float]:
    """Finds natural audio pause timestamps using ffmpeg silencedetect filter."""
    silence_starts: List[float] = []
    cmd = [
        get_ffmpeg_bin(),
        "-i", str(video_path),
        "-af", f"silencedetect=noise={noise_db}dB:d={min_duration}",
        "-f", "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        for line in proc.stderr.splitlines():
            match = re.search(r"silence_start:\s*([0-9\.]+)", line)
            if match:
                silence_starts.append(round(float(match.group(1)), 2))
    except Exception as e:
        logger.warning("ffmpeg silencedetect failed: %s", e)
    return silence_starts


class VideoSegmenter:
    """Analyzes a video file to produce candidate cut points."""

    def analyze(self, video_path: Path) -> List[float]:
        """Combines visual scene cuts and audio pauses into a sorted list of timestamps."""
        cuts = detect_visual_scene_cuts(video_path)
        silences = detect_audio_silences(video_path)
        combined = sorted(list(set(cuts + silences)))
        if not combined:
            # Fallback uniform splits every 30s
            combined = [30.0, 60.0, 90.0, 120.0]
        return combined
