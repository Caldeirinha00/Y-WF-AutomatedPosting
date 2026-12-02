"""State machine and SQLite persistence for videos and clips."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional


class VideoState(str, Enum):
    DETECTED = "DETECTED"
    DOWNLOADED = "DOWNLOADED"
    TRANSCRIBED = "TRANSCRIBED"
    PLANNED = "PLANNED"
    RENDERED = "RENDERED"
    PUBLISHING = "PUBLISHING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class ClipState(str, Enum):
    PLANNED = "PLANNED"
    RENDERED = "RENDERED"
    APPROVED = "APPROVED"
    SCHEDULED = "SCHEDULED"
    UPLOADING = "UPLOADING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


class StateManager:
    """Manages SQLite database state for the automated shorts pipeline."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Provides a managed SQLite connection that closes immediately upon exit."""
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        """Initializes tables and indexes if they do not exist."""
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    published_at TEXT,
                    duration REAL,
                    file_path TEXT,
                    file_hash TEXT,
                    playlist_id TEXT,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_videos_status ON videos (status);
                CREATE INDEX IF NOT EXISTS idx_videos_published_at ON videos (published_at);

                CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY,
                    video_id TEXT NOT NULL,
                    part_number INTEGER NOT NULL,
                    total_parts INTEGER NOT NULL,
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    hook TEXT NOT NULL,
                    score REAL NOT NULL,
                    render_path TEXT,
                    file_hash TEXT,
                    status TEXT NOT NULL,
                    youtube_id TEXT,
                    scheduled_at TEXT,
                    published_at TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (video_id) REFERENCES videos (id) ON DELETE CASCADE,
                    UNIQUE(video_id, part_number)
                );

                CREATE INDEX IF NOT EXISTS idx_clips_video_id ON clips (video_id);
                CREATE INDEX IF NOT EXISTS idx_clips_status ON clips (status);
                CREATE INDEX IF NOT EXISTS idx_clips_scheduled_at ON clips (scheduled_at);
                """
            )
            # Ensure playlist_id column exists on older databases
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(videos);").fetchall()]
            if "playlist_id" not in cols:
                conn.execute("ALTER TABLE videos ADD COLUMN playlist_id TEXT;")

    # ---------------- Videos ----------------

    def add_video(
        self,
        video_id: str,
        title: str,
        channel_id: str,
        published_at: Optional[str] = None,
        duration: Optional[float] = None,
    ) -> bool:
        """Registers a newly detected video. Returns True if inserted, False if already registered."""
        now = utc_now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO videos (
                    id, title, channel_id, published_at, duration, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    video_id,
                    title,
                    channel_id,
                    published_at or now,
                    duration,
                    VideoState.DETECTED.value,
                    now,
                    now,
                ),
            )
            return cursor.rowcount > 0

    def get_video(self, video_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single video by ID."""
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM videos WHERE id = ?;", (video_id,)).fetchone()
            return dict(row) if row else None

    def get_next_pending_video(self) -> Optional[Dict[str, Any]]:
        """
        Retrieves the next video to process in queue.
        Order: Oldest published video that is not COMPLETE and not FAILED.
        """
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM videos 
                WHERE status NOT IN (?, ?)
                ORDER BY published_at ASC, created_at ASC
                LIMIT 1;
                """,
                (VideoState.COMPLETE.value, VideoState.FAILED.value),
            ).fetchone()
            return dict(row) if row else None

    def update_video_status(
        self,
        video_id: str,
        status: VideoState,
        file_path: Optional[str] = None,
        file_hash: Optional[str] = None,
        duration: Optional[float] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Updates video state and associated metadata."""
        now = utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                UPDATE videos SET
                    status = ?,
                    file_path = COALESCE(?, file_path),
                    file_hash = COALESCE(?, file_hash),
                    duration = COALESCE(?, duration),
                    error_message = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    status.value,
                    file_path,
                    file_hash,
                    duration,
                    error_message,
                    now,
                    video_id,
                ),
            )

    # ---------------- Clips ----------------

    def save_clips(self, video_id: str, clips_data: List[Dict[str, Any]]) -> None:
        """Atomically saves or updates the planned clips for a video."""
        now = utc_now_iso()
        total_parts = len(clips_data)
        with self._connection() as conn:
            for part_num, clip in enumerate(clips_data, start=1):
                clip_id = f"{video_id}_part_{part_num}"
                conn.execute(
                    """
                    INSERT INTO clips (
                        id, video_id, part_number, total_parts, start_time, end_time,
                        hook, score, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(video_id, part_number) DO UPDATE SET
                        start_time = excluded.start_time,
                        end_time = excluded.end_time,
                        hook = excluded.hook,
                        score = excluded.score,
                        total_parts = excluded.total_parts,
                        updated_at = excluded.updated_at
                    WHERE status = ?;
                    """,
                    (
                        clip_id,
                        video_id,
                        part_num,
                        total_parts,
                        clip["start"],
                        clip["end"],
                        clip["hook"],
                        clip.get("score", 1.0),
                        ClipState.PLANNED.value,
                        now,
                        now,
                        ClipState.PLANNED.value,
                    ),
                )

    def get_clips_for_video(self, video_id: str) -> List[Dict[str, Any]]:
        """Returns all clips associated with a video, sorted by part number."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM clips WHERE video_id = ? ORDER BY part_number ASC;",
                (video_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_clip(self, clip_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single clip by its ID."""
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM clips WHERE id = ?;", (clip_id,)).fetchone()
            return dict(row) if row else None

    def update_clip_status(
        self,
        clip_id: str,
        status: ClipState,
        render_path: Optional[str] = None,
        file_hash: Optional[str] = None,
        youtube_id: Optional[str] = None,
        scheduled_at: Optional[str] = None,
        published_at: Optional[str] = None,
        error_message: Optional[str] = None,
        increment_retry: bool = False,
    ) -> None:
        """Updates clip status, output path, YouTube ID and timestamps."""
        now = utc_now_iso()
        with self._connection() as conn:
            retry_expr = "retry_count + 1" if increment_retry else "retry_count"
            conn.execute(
                f"""
                UPDATE clips SET
                    status = ?,
                    render_path = COALESCE(?, render_path),
                    file_hash = COALESCE(?, file_hash),
                    youtube_id = COALESCE(?, youtube_id),
                    scheduled_at = COALESCE(?, scheduled_at),
                    published_at = COALESCE(?, published_at),
                    error_message = ?,
                    retry_count = {retry_expr},
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    status.value,
                    render_path,
                    file_hash,
                    youtube_id,
                    scheduled_at,
                    published_at,
                    error_message,
                    now,
                    clip_id,
                ),
            )

    def get_unapproved_clips(self) -> List[Dict[str, Any]]:
        """Fetches all rendered clips waiting for manual approval."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT c.*, v.title as video_title 
                FROM clips c
                JOIN videos v ON c.video_id = v.id
                WHERE c.status = ?
                ORDER BY c.created_at ASC, c.part_number ASC;
                """,
                (ClipState.RENDERED.value,),
            ).fetchall()
            return [dict(r) for r in rows]

    def approve_clip(self, clip_id: str) -> bool:
        """Transitions a clip from RENDERED to APPROVED."""
        now = utc_now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                UPDATE clips SET status = ?, updated_at = ?
                WHERE id = ? AND status = ?;
                """,
                (ClipState.APPROVED.value, now, clip_id, ClipState.RENDERED.value),
            )
            return cursor.rowcount > 0

    def approve_all_clips_for_video(self, video_id: str) -> int:
        """Approves all rendered clips for a given video."""
        now = utc_now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                UPDATE clips SET status = ?, updated_at = ?
                WHERE video_id = ? AND status = ?;
                """,
                (ClipState.APPROVED.value, now, video_id, ClipState.RENDERED.value),
            )
            return cursor.rowcount

    def check_and_update_video_completion(self, video_id: str) -> bool:
        """
        Verifies if all clips for a video are published.
        If all are published, marks video as COMPLETE.
        """
        clips = self.get_clips_for_video(video_id)
        if not clips:
            return False

        all_published = all(c["status"] == ClipState.PUBLISHED.value for c in clips)
        if all_published:
            self.update_video_status(video_id, VideoState.COMPLETE)
            return True
        return False

    def get_published_youtube_ids(self) -> List[str]:
        """Returns all YouTube IDs of published clips (used for remote deletion during nuke)."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT youtube_id FROM clips WHERE youtube_id IS NOT NULL AND status = ?;",
                (ClipState.PUBLISHED.value,),
            ).fetchall()
            return [r["youtube_id"] for r in rows if r["youtube_id"]]

    def set_video_playlist_id(self, video_id: str, playlist_id: str) -> None:
        """Persists the YouTube playlist ID created for this video's Shorts series."""
        now = utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                "UPDATE videos SET playlist_id = ?, updated_at = ? WHERE id = ?;",
                (playlist_id, now, video_id),
            )

    def count_published_today(self) -> int:
        """Counts how many real (non-dry-run) clips were published today (UTC)."""
        today_prefix = datetime.now(timezone.utc).date().isoformat()
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT count(*) FROM clips
                WHERE status = ? AND published_at LIKE ? AND (youtube_id IS NULL OR youtube_id NOT LIKE 'dry_run_%');
                """,
                (ClipState.PUBLISHED.value, f"{today_prefix}%"),
            ).fetchone()
            return int(row[0]) if row else 0

    def get_pipeline_stats(self) -> Dict[str, Any]:
        """Generates summary statistics for the web dashboard."""
        with self._connection() as conn:
            video_counts = dict(
                conn.execute("SELECT status, count(*) FROM videos GROUP BY status;").fetchall()
            )
            clip_counts = dict(
                conn.execute("SELECT status, count(*) FROM clips GROUP BY status;").fetchall()
            )
            total_videos = conn.execute("SELECT count(*) FROM videos;").fetchone()[0]
            total_clips = conn.execute("SELECT count(*) FROM clips;").fetchone()[0]

            return {
                "total_videos": total_videos,
                "total_clips": total_clips,
                "video_states": video_counts,
                "clip_states": clip_counts,
            }
