"""YouTube Data API v3 publisher with rate-limiting, playlist aggregation, and idempotency."""

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import urllib.parse
import urllib.request
from src.state import StateManager, ClipState, VideoState

logger = logging.getLogger(__name__)


class YouTubePublisher:
    """Manages Shorts uploading and linking using YouTube Data API."""

    def __init__(
        self,
        secrets_dir: Path,
        state_mgr: StateManager,
        dry_run: bool = True,
        daily_limit: int = 3,
    ) -> None:
        self.secrets_dir = Path(secrets_dir)
        self.state_mgr = state_mgr
        self.dry_run = dry_run
        self.daily_limit = daily_limit
        self.token_file = self.secrets_dir / "token.json"

    def _get_access_token(self) -> Optional[str]:
        """Loads and returns valid OAuth access token from secrets volume."""
        if not self.token_file.is_file():
            return None
        try:
            with open(self.token_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("access_token")
        except Exception as e:
            logger.error("Failed to read token.json: %s", e)
            return None

    def check_duplicate_on_channel(self, title: str) -> Optional[str]:
        """Checks if a video with the exact title already exists on the authenticated channel."""
        token = self._get_access_token()
        if not token:
            return None

        query = urllib.parse.urlencode({
            "part": "snippet",
            "forMine": "true",
            "q": title,
            "type": "video",
            "maxResults": 5,
        })
        url = f"https://www.googleapis.com/youtube/v3/search?{query}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
                for item in data.get("items", []):
                    if item["snippet"]["title"].strip() == title.strip():
                        return item["id"]["videoId"]
        except Exception as e:
            logger.warning("Duplicate check failed (%s); proceeding safely.", e)
        return None

    def build_metadata(
        self,
        clip: Dict[str, Any],
        video: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Builds title, description, and tags for YouTube Shorts."""
        hook = clip["hook"]
        part = clip["part_number"]
        total = clip["total_parts"]
        orig_title = video.get("title", "")
        orig_id = video.get("id", "")

        title = f"{hook} | Parte {part}/{total}"
        # Title must be <= 100 characters for YouTube
        if len(title) > 95:
            title = title[:92] + "..."

        description = (
            f"Parte {part} de {total} da série sobre: {orig_title}\n\n"
            f"Vídeo original completo: https://www.youtube.com/watch?v={orig_id}\n\n"
            f"#Shorts #video #{orig_title.replace(' ', '')[:15]}"
        )

        return {
            "snippet": {
                "title": title,
                "description": description,
                "tags": ["Shorts", "Series", f"Parte {part}"],
                "categoryId": "22",  # People & Blogs
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
            },
        }

    def publish_clip(self, clip: Dict[str, Any], video: Dict[str, Any]) -> Optional[str]:
        """
        Publishes a single clip respecting DRY_RUN, approval status and idempotency.
        Transitions state: RENDERED -> APPROVED -> UPLOADING -> PUBLISHED.
        """
        clip_id = clip["id"]
        status = clip["status"]

        if status not in (ClipState.APPROVED.value, ClipState.SCHEDULED.value):
            logger.info("Clip %s not yet approved (status: %s). Skipping upload.", clip_id, status)
            return None

        if not self.dry_run and self.state_mgr.count_published_today() >= self.daily_limit:
            logger.info(
                "Daily upload limit (%d) reached for today; keeping clip %s queued.",
                self.daily_limit, clip_id,
            )
            return None

        # Idempotency transition: mark UPLOADING
        self.state_mgr.update_clip_status(clip_id, ClipState.UPLOADING)

        metadata = self.build_metadata(clip, video)
        title = metadata["snippet"]["title"]

        if self.dry_run:
            logger.info("[DRY_RUN] Simulating upload for %s: '%s'", clip_id, title)
            mock_yt_id = f"dry_run_{clip_id}"
            now = datetime.now(timezone.utc).isoformat()
            self.state_mgr.update_clip_status(
                clip_id,
                ClipState.PUBLISHED,
                youtube_id=mock_yt_id,
                published_at=now,
            )
            self._ensure_and_add_to_playlist(video, mock_yt_id)
            self._handle_part_chaining(video["id"], clip, mock_yt_id)
            return mock_yt_id

        # 1. Check for duplicates before upload
        existing_yt_id = self.check_duplicate_on_channel(title)
        if existing_yt_id:
            logger.info("Clip %s already found on channel as %s", clip_id, existing_yt_id)
            now = datetime.now(timezone.utc).isoformat()
            self.state_mgr.update_clip_status(
                clip_id,
                ClipState.PUBLISHED,
                youtube_id=existing_yt_id,
                published_at=now,
            )
            return existing_yt_id

        token = self._get_access_token()
        if not token:
            logger.error("No valid OAuth token in %s. Upload failed.", self.token_file)
            self.state_mgr.update_clip_status(
                clip_id, ClipState.FAILED, error_message="Missing OAuth token in secrets volume"
            )
            return None

        # 2. Upload video with exponential backoff
        render_path = Path(clip["render_path"])
        if not render_path.is_file():
            self.state_mgr.update_clip_status(
                clip_id, ClipState.FAILED, error_message=f"File not found: {render_path}"
            )
            return None

        uploaded_yt_id = self._upload_resumable(token, metadata, render_path)
        if uploaded_yt_id:
            now = datetime.now(timezone.utc).isoformat()
            self.state_mgr.update_clip_status(
                clip_id,
                ClipState.PUBLISHED,
                youtube_id=uploaded_yt_id,
                published_at=now,
            )
            logger.info("Published %s to YouTube: %s", clip_id, uploaded_yt_id)
            self._ensure_and_add_to_playlist(video, uploaded_yt_id)
            self._handle_part_chaining(video["id"], clip, uploaded_yt_id)
            return uploaded_yt_id
        else:
            self.state_mgr.update_clip_status(
                clip_id, ClipState.FAILED, error_message="Upload failed after retries", increment_retry=True
            )
            return None

    def _upload_resumable(
        self,
        token: str,
        metadata: Dict[str, Any],
        file_path: Path,
        max_retries: int = 4,
    ) -> Optional[str]:
        """Performs resumable video upload to YouTube Data API with exponential backoff."""
        init_url = (
            "https://www.googleapis.com/upload/youtube/v3/videos"
            "?uploadType=resumable&part=snippet,status"
        )
        body = json.dumps(metadata).encode("utf-8")
        file_size = os.path.getsize(file_path)

        for attempt in range(1, max_retries + 1):
            try:
                # Initiate session
                init_req = urllib.request.Request(
                    init_url,
                    data=body,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json; charset=UTF-8",
                        "X-Upload-Content-Length": str(file_size),
                        "X-Upload-Content-Type": "video/mp4",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(init_req, timeout=30) as resp:
                    upload_uri = resp.headers.get("Location")

                if not upload_uri:
                    raise ValueError("No upload Location header returned by YouTube API")

                # Upload binary data
                with open(file_path, "rb") as f:
                    media_req = urllib.request.Request(
                        upload_uri,
                        data=f,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "video/mp4",
                            "Content-Length": str(file_size),
                        },
                        method="PUT",
                    )
                    with urllib.request.urlopen(media_req, timeout=120) as media_resp:
                        res = json.loads(media_resp.read().decode())
                        return res.get("id")

            except Exception as e:
                backoff = 2 ** attempt
                logger.warning(
                    "Upload attempt %d/%d failed: %s. Backing off %ds...",
                    attempt, max_retries, e, backoff
                )
                time.sleep(backoff)

        return None

    def _handle_part_chaining(self, video_id: str, current_clip: Dict[str, Any], current_yt_id: str) -> None:
        """Links current part to previous and next parts and updates video completion."""
        # Check if previous part exists to pin comment pointing to this current part
        part_num = current_clip["part_number"]
        if part_num > 1:
            prev_clip_id = f"{video_id}_part_{part_num - 1}"
            prev_clip = self.state_mgr.get_clip(prev_clip_id)
            if prev_clip and prev_clip.get("youtube_id"):
                self._post_next_part_comment(prev_clip["youtube_id"], part_num, current_yt_id)

        # Check if all clips are published to complete video
        if self.state_mgr.check_and_update_video_completion(video_id):
            logger.info("Video %s: Todas as partes publicadas com sucesso!", video_id)
            logger.info("À espera de novo vídeo.")

    def _post_next_part_comment(self, prev_yt_id: str, next_part_num: int, next_yt_id: str) -> None:
        """Pins or posts a comment on the previous part linking to the next."""
        if self.dry_run:
            logger.info(
                "[DRY_RUN] Comment on %s: 'Assiste à Parte %d aqui: https://youtube.com/shorts/%s'",
                prev_yt_id, next_part_num, next_yt_id
            )
            return

        token = self._get_access_token()
        if not token:
            return

        url = "https://www.googleapis.com/youtube/v3/commentThreads?part=snippet"
        body = json.dumps({
            "snippet": {
                "videoId": prev_yt_id,
                "topLevelComment": {
                    "snippet": {
                        "textOriginal": f"👉 Assiste à Parte {next_part_num} aqui: https://youtube.com/shorts/{next_yt_id}"
                    }
                }
            }
        }).encode("utf-8")

        try:
            req = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            urllib.request.urlopen(req, timeout=15)
            logger.info("Chaining comment posted on previous part %s", prev_yt_id)
        except Exception as e:
            logger.warning("Could not post chaining comment: %s", e)

    def _ensure_and_add_to_playlist(self, video: Dict[str, Any], short_yt_id: str) -> None:
        """Creates a YouTube playlist named after the source video (if needed) and adds the Short."""
        video_id = video["id"]
        playlist_title = (video.get("title") or f"Shorts {video_id}")[:140]

        if self.dry_run:
            if not video.get("playlist_id"):
                mock_pl = f"dry_run_pl_{video_id}"
                self.state_mgr.set_video_playlist_id(video_id, mock_pl)
                video["playlist_id"] = mock_pl
                logger.info("[DRY_RUN] Created playlist '%s' (%s)", playlist_title, mock_pl)
            logger.info("[DRY_RUN] Added %s to playlist %s", short_yt_id, video["playlist_id"])
            return

        token = self._get_access_token()
        if not token:
            return

        playlist_id = video.get("playlist_id")
        if not playlist_id:
            create_url = "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status"
            create_body = json.dumps({
                "snippet": {"title": playlist_title, "description": f"Série de Shorts: {playlist_title}"},
                "status": {"privacyStatus": "public"},
            }).encode("utf-8")
            try:
                req = urllib.request.Request(
                    create_url,
                    data=create_body,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    playlist_id = json.loads(resp.read().decode()).get("id")
                    if playlist_id:
                        self.state_mgr.set_video_playlist_id(video_id, playlist_id)
                        video["playlist_id"] = playlist_id
            except Exception as e:
                logger.warning("Could not create playlist '%s': %s", playlist_title, e)
                return

        if playlist_id:
            item_url = "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet"
            item_body = json.dumps({
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": short_yt_id},
                }
            }).encode("utf-8")
            try:
                req = urllib.request.Request(
                    item_url,
                    data=item_body,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=15)
                logger.info("Added %s to playlist %s", short_yt_id, playlist_id)
            except Exception as e:
                logger.warning("Could not add %s to playlist %s: %s", short_yt_id, playlist_id, e)
