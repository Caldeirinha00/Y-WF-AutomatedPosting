"""YouTube channel video detector using YouTube Data API v3."""

import logging
import re
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request
import json
from src.state import StateManager
from src.rotator import KeyRotator

logger = logging.getLogger(__name__)


def extract_channel_handle(channel_url: str) -> Optional[str]:
    """Extracts @handle or channel ID from YouTube URL."""
    match = re.search(r"youtube\.com/@([\w\.-]+)", channel_url)
    if match:
        return match.group(1)
    match_id = re.search(r"youtube\.com/channel/(UC[\w-]+)", channel_url)
    if match_id:
        return match_id.group(1)
    return None


class YouTubeDetector:
    """Monitors a YouTube channel for new video uploads with automatic key rotation on quota limits."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        state_mgr: Optional[StateManager] = None,
        api_keys: Optional[List[str]] = None,
    ) -> None:
        keys: List[str] = []
        if api_keys:
            keys.extend(api_keys)
        elif api_key:
            keys.append(api_key)

        self.rotator = KeyRotator(keys, name="YouTube Data API")
        self.state_mgr = state_mgr

    @property
    def api_key(self) -> Optional[str]:
        return self.rotator.get_current_key()

    def _execute_api_call(self, endpoint: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Executes a request to YouTube Data API with automatic key rotation on quota exceeded."""
        if self.rotator.total_keys == 0:
            return None

        attempts = max(1, self.rotator.total_keys)
        for attempt in range(attempts):
            active_key = self.rotator.get_current_key()
            req_params = dict(params)
            req_params["key"] = active_key
            url = f"{endpoint}?{urllib.parse.urlencode(req_params)}"

            try:
                req = urllib.request.Request(url, headers={"User-Agent": "shorts-sandbox/1.0"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                err_body = e.read().decode(errors="ignore") if hasattr(e, "read") else ""
                is_quota = e.code == 403 and any(w in err_body.lower() for w in ["quota", "quotaexceeded", "daily_limit"])
                if is_quota and self.rotator.total_keys > 1:
                    self.rotator.rotate_key("YouTube Data API quotaExceeded")
                    continue
                logger.error("HTTP error %d querying %s: %s", e.code, endpoint, err_body[:200])
                break
            except Exception as e:
                logger.error("Error querying YouTube API (%s): %s", endpoint, e)
                break
        return None

    def fetch_channel_upload_playlist_id(self, channel_url: str) -> Optional[str]:
        """Resolves the upload playlist ID (UU...) from channel URL."""
        if self.rotator.total_keys == 0:
            return None

        handle = extract_channel_handle(channel_url)
        if not handle:
            logger.error("Could not parse YouTube channel URL: %s", channel_url)
            return None

        # If it's already a channel ID starting with UC, convert to UU playlist
        if handle.startswith("UC"):
            return "UU" + handle[2:]

        data = self._execute_api_call(
            "https://www.googleapis.com/youtube/v3/channels",
            {"part": "contentDetails", "forHandle": f"@{handle}"},
        )
        if data:
            items = data.get("items", [])
            if items:
                return items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        return None

    def fetch_channel_videos(self, channel_url: str, max_results: int = 10) -> List[Dict[str, Any]]:
        """Fetches recent videos from a channel's uploads playlist without modifying DB state."""
        videos: List[Dict[str, Any]] = []

        if self.rotator.total_keys == 0:
            logger.info("YOUTUBE_API_KEYS not set; cannot query YouTube API for %s.", channel_url)
            return videos

        uploads_playlist_id = self.fetch_channel_upload_playlist_id(channel_url)
        if not uploads_playlist_id:
            logger.warning("Uploads playlist not found for %s", channel_url)
            return videos

        data = self._execute_api_call(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            {"part": "snippet", "playlistId": uploads_playlist_id, "maxResults": max_results},
        )
        if not data:
            return videos

        for item in data.get("items", []):
            snippet = item["snippet"]
            videos.append({
                "id": snippet["resourceId"]["videoId"],
                "title": snippet.get("title", ""),
                "channel_id": snippet.get("channelId", ""),
                "published_at": snippet.get("publishedAt"),
            })

        return videos

    def check_for_new_videos(self, channel_url: str, max_results: int = 10) -> List[Dict[str, Any]]:
        """Queries the uploads playlist and registers any newly found primary videos."""
        new_videos: List[Dict[str, Any]] = []
        items = self.fetch_channel_videos(channel_url, max_results=max_results)

        for item in items:
            if self.state_mgr:
                inserted = self.state_mgr.add_video(
                    video_id=item["id"],
                    title=item["title"],
                    channel_id=item["channel_id"],
                    published_at=item["published_at"],
                )
                if inserted:
                    logger.info("Detected new video: %s (%s)", item["title"], item["id"])
                    new_videos.append({
                        "id": item["id"],
                        "title": item["title"],
                        "published_at": item["published_at"],
                    })

        return new_videos
