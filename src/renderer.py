"""ffmpeg-based 9:16 vertical video renderer with subtitles and Part overlay."""

import hashlib
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
from src.downloader import probe_video_duration
from src.state import StateManager, ClipState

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


def format_ass_time(seconds: float) -> str:
    """Formats float seconds into ASS timestamp format (H:MM:SS.cs)."""
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        cs = 99
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def generate_ass_subtitles(
    words: List[Dict[str, Any]],
    clip_start: float,
    clip_end: float,
    output_ass: Path,
) -> Path:
    """Creates an Advanced SubStation Alpha (.ass) subtitle file with word-by-word timing."""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,0,2,80,80,360,1
Style: Highlight,Arial,68,&H0000FFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,0,2,80,80,360,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: List[str] = []
    # Filter words within the clip range
    clip_words = [
        w for w in words
        if w.get("start", 0) >= clip_start - 0.2 and w.get("end", 0) <= clip_end + 0.2
    ]

    # Group words into 3-5 word subtitle lines
    chunk_size = 4
    for i in range(0, len(clip_words), chunk_size):
        chunk = clip_words[i : i + chunk_size]
        if not chunk:
            continue
        line_start = max(0.0, chunk[0]["start"] - clip_start)
        line_end = max(line_start + 0.5, chunk[-1]["end"] - clip_start)

        t_start = format_ass_time(line_start)
        t_end = format_ass_time(line_end)
        line_text = " ".join(w["word"] for w in chunk)

        events.append(f"Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{line_text}")

    output_ass.write_text(header + "\n".join(events), encoding="utf-8")
    return output_ass


class VideoRenderer:
    """Renders vertical 9:16 Shorts with burned captions and overlays."""

    def __init__(self, output_dir: Path, state_mgr: StateManager) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.state_mgr = state_mgr

    def render_clip(
        self,
        video_id: str,
        source_video: Path,
        clip_data: Dict[str, Any],
        words: List[Dict[str, Any]],
        background_video: Optional[Path] = None,
        layout: str = "fullscreen",
    ) -> Path:
        """
        Renders an individual short clip (1080x1920) with burned captions and Parte X/Y overlay.
        If background_video is provided:
          - layout='fullscreen': uses audio from source_video and visuals from background_video.
          - layout='split': top half from source_video, bottom half from background_video, audio from source_video.
        """
        clip_id = clip_data["id"]
        part_num = clip_data["part_number"]
        total_parts = clip_data["total_parts"]
        start_time = clip_data["start_time"]
        end_time = clip_data["end_time"]
        duration = end_time - start_time

        output_file = self.output_dir / f"{video_id}_part_{part_num}.mp4"
        ass_file = self.output_dir / f"{clip_id}_subs.ass"
        generate_ass_subtitles(words, start_time, end_time, ass_file)

        use_bg = background_video is not None and Path(background_video).is_file()
        logger.info(
            "Rendering %s (Parte %d/%d, %.1fs-%.1fs, bg=%s, layout=%s)...",
            clip_id,
            part_num,
            total_parts,
            start_time,
            end_time,
            Path(background_video).name if use_bg else "none",
            layout if use_bg else "single",
        )

        # Escape path for ffmpeg subtitles filter (replace backslashes and escape colons)
        ass_filter_path = str(ass_file).replace("\\", "/").replace(":", "\\:")

        drawtext_filter = (
            f"drawtext=text='PARTE {part_num}\\%/{total_parts}':fontcolor=white:fontsize=54:"
            f"box=1:boxcolor=black@0.65:boxborderw=12:x=(w-text_w)/2:y=140:enable='between(t,0,3.5)'"
        )
        audio_filter = (
            f"[0:a]atrim=start={start_time}:end={end_time},asetpts=PTS-STARTPTS,"
            f"loudnorm=I=-14:LRA=11:TP=-1.5[outa]"
        )

        inputs = ["-i", str(source_video)]

        if use_bg:
            bg_path = Path(background_video)
            bg_duration = probe_video_duration(bg_path)
            bg_offset = 0.0
            if bg_duration > duration + 1.0:
                usable = bg_duration - duration
                bg_offset = ((part_num - 1) * duration) % usable

            inputs.extend(["-stream_loop", "-1", "-ss", f"{bg_offset:.2f}", "-i", str(bg_path)])

            if layout == "split":
                filter_complex = (
                    f"[0:v]trim=start={start_time}:end={end_time},setpts=PTS-STARTPTS,"
                    f"scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960,setsar=1[top];"
                    f"[1:v]trim=duration={duration},setpts=PTS-STARTPTS,"
                    f"scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960,setsar=1[bottom];"
                    f"[top][bottom]vstack=inputs=2,"
                    f"subtitles='{ass_filter_path}',{drawtext_filter}[outv];"
                    f"{audio_filter}"
                )
            else:
                # Fullscreen background visuals + primary channel audio
                filter_complex = (
                    f"[1:v]trim=duration={duration},setpts=PTS-STARTPTS,"
                    f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
                    f"subtitles='{ass_filter_path}',{drawtext_filter}[outv];"
                    f"{audio_filter}"
                )
        else:
            # Single-source blurred pillarbox
            filter_complex = (
                f"[0:v]trim=start={start_time}:end={end_time},setpts=PTS-STARTPTS,split=2[bg][fg];"
                f"[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:5[bg_blur];"
                f"[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fg_scaled];"
                f"[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2,"
                f"subtitles='{ass_filter_path}',{drawtext_filter}[outv];"
                f"{audio_filter}"
            )

        cmd = [
            get_ffmpeg_bin(),
            "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[outv]",
            "-map", "[outa]",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "22",
            "-c:a", "aac",
            "-b:a", "192k",
            "-t", str(duration),
            str(output_file),
        ]

        subprocess.run(cmd, check=True, capture_output=True)

        # Generate thumbnail
        thumb_file = self.output_dir / f"{video_id}_part_{part_num}_thumb.jpg"
        thumb_cmd = [
            get_ffmpeg_bin(),
            "-y",
            "-ss", "00:00:01.5",
            "-i", str(output_file),
            "-vframes", "1",
            "-q:v", "2",
            str(thumb_file),
        ]
        subprocess.run(thumb_cmd, capture_output=True)

        # Cleanup intermediate subtitle file
        if ass_file.is_file():
            ass_file.unlink()

        # Compute output hash
        hasher = hashlib.sha256()
        with open(output_file, "rb") as f:
            while chunk := f.read(1024 * 1024):
                hasher.update(chunk)
        file_hash = hasher.hexdigest()

        self.state_mgr.update_clip_status(
            clip_id=clip_id,
            status=ClipState.RENDERED,
            render_path=str(output_file),
            file_hash=file_hash,
        )

        logger.info("Rendered %s -> %s (hash: %s...)", clip_id, output_file.name, file_hash[:8])
        return output_file
