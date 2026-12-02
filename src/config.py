"""Configuration management and structured logging for shorts-sandbox."""

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
import yaml
from pydantic import BaseModel, Field


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: Dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)
        if hasattr(record, "extra") and isinstance(record.extra, dict):
            log_entry.update(record.extra)
        return json.dumps(log_entry, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    """Configures structured JSON logging on stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    root_logger.handlers = [handler]


class AppConfig(BaseModel):
    """Application configuration schema."""

    source_channel_url: str = Field(..., description="YouTube channel URL for primary audio/content")
    background_channel_url: Optional[str] = Field(
        None, description="Optional second YouTube channel URL for satisfying/engaging background visuals"
    )
    background_layout: Literal["fullscreen", "split"] = Field(
        "fullscreen",
        description="Layout when background video is used: 'fullscreen' (bg visual + main audio) or 'split' (top main, bottom bg)",
    )
    dry_run: bool = Field(True, description="When True, skip publishing and save to output_dir")
    require_approval: bool = Field(True, description="Require manual approval before publishing")

    poll_interval_minutes: int = Field(30, ge=1, description="Interval between channel checks")
    daily_upload_limit: int = Field(3, ge=1, le=50, description="Maximum Shorts published per day")
    schedule_pacing_hours: int = Field(4, ge=1, description="Hours between scheduled uploads")

    clip_min_duration_sec: float = Field(20.0, ge=5.0, description="Minimum clip duration in seconds")
    clip_max_duration_sec: float = Field(59.0, le=60.0, description="Maximum clip duration in seconds")

    whisper_model: str = Field("small", description="Whisper model size (tiny, base, small, medium)")
    llm_provider: str = Field("gemini", description="LLM provider for clip planning")
    llm_model: str = Field("gemini-2.5-flash", description="LLM model identifier")

    data_dir: Path = Field(default=Path("/data"))
    output_dir: Path = Field(default=Path("/data/output"))
    work_dir: Path = Field(default=Path("/data/work"))
    backgrounds_dir: Path = Field(default=Path("/data/backgrounds"))
    db_path: Path = Field(default=Path("/data/db/state.db"))
    secrets_dir: Path = Field(default=Path("/run/secrets"))
    models_dir: Path = Field(default=Path("/models"))

    gemini_api_key: Optional[str] = Field(None, description="Primary API key for Gemini LLM planner")
    youtube_api_key: Optional[str] = Field(None, description="Primary API key for YouTube Data API reading")

    gemini_api_keys: List[str] = Field(default_factory=list, description="List of Gemini API keys for rotation")
    youtube_api_keys: List[str] = Field(default_factory=list, description="List of YouTube API keys for rotation")


def _parse_keys_list(raw_val: Any) -> List[str]:
    """Parses a comma, semicolon, or newline separated string of keys into a list."""
    if not raw_val:
        return []
    if isinstance(raw_val, list):
        return [str(k).strip() for k in raw_val if str(k).strip()]
    if isinstance(raw_val, str):
        parts = re.split(r"[,;\n\r]+", raw_val)
        return [p.strip() for p in parts if p.strip()]
    return []


def _load_dotenv_file() -> None:
    """Lightweight loader for .env file without external dependencies."""
    for p in (Path(".env"), Path(__file__).resolve().parent.parent / ".env"):
        if p.is_file():
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    if key not in os.environ:
                        os.environ[key] = val
            break


def _read_bool_env(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes", "y", "on")


def load_config(config_path: Path | str = "config.yaml") -> AppConfig:
    """Loads configuration from a YAML file and overrides with environment variables."""
    _load_dotenv_file()
    cfg_file = Path(config_path)
    data: Dict[str, Any] = {}

    if cfg_file.is_file():
        with open(cfg_file, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
            if isinstance(loaded, dict):
                data = loaded

    # Environment variable overrides
    if "SOURCE_CHANNEL_URL" in os.environ and os.environ["SOURCE_CHANNEL_URL"].strip():
        data["source_channel_url"] = os.environ["SOURCE_CHANNEL_URL"].strip()
    if "BACKGROUND_CHANNEL_URL" in os.environ:
        bg_url = os.environ["BACKGROUND_CHANNEL_URL"].strip()
        data["background_channel_url"] = bg_url or None
    if "BACKGROUND_LAYOUT" in os.environ and os.environ["BACKGROUND_LAYOUT"].strip():
        data["background_layout"] = os.environ["BACKGROUND_LAYOUT"].strip().lower()
    if "DRY_RUN" in os.environ:
        data["dry_run"] = _read_bool_env("DRY_RUN", data.get("dry_run", True))
    if "REQUIRE_APPROVAL" in os.environ:
        data["require_approval"] = _read_bool_env("REQUIRE_APPROVAL", data.get("require_approval", True))
    if "POLL_INTERVAL_MINUTES" in os.environ:
        data["poll_interval_minutes"] = int(os.environ["POLL_INTERVAL_MINUTES"])
    if "DAILY_UPLOAD_LIMIT" in os.environ:
        data["daily_upload_limit"] = int(os.environ["DAILY_UPLOAD_LIMIT"])
    if "WHISPER_MODEL" in os.environ:
        data["whisper_model"] = os.environ["WHISPER_MODEL"]
    if "LLM_PROVIDER" in os.environ:
        data["llm_provider"] = os.environ["LLM_PROVIDER"]
    if "LLM_MODEL" in os.environ:
        data["llm_model"] = os.environ["LLM_MODEL"]
    if "DATA_DIR" in os.environ:
        data["data_dir"] = Path(os.environ["DATA_DIR"])
    if "OUTPUT_DIR" in os.environ:
        data["output_dir"] = Path(os.environ["OUTPUT_DIR"])
    if "WORK_DIR" in os.environ:
        data["work_dir"] = Path(os.environ["WORK_DIR"])
    if "BACKGROUNDS_DIR" in os.environ:
        data["backgrounds_dir"] = Path(os.environ["BACKGROUNDS_DIR"])
    if "DB_PATH" in os.environ:
        data["db_path"] = Path(os.environ["DB_PATH"])
    if "SECRETS_DIR" in os.environ:
        data["secrets_dir"] = Path(os.environ["SECRETS_DIR"])
    if "MODELS_DIR" in os.environ:
        data["models_dir"] = Path(os.environ["MODELS_DIR"])

    # Secrets from environment (single or multi-key comma-separated)
    env_gemini = os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY")
    gemini_keys = _parse_keys_list(env_gemini) or _parse_keys_list(data.get("gemini_api_keys")) or _parse_keys_list(data.get("gemini_api_key"))
    data["gemini_api_keys"] = gemini_keys
    data["gemini_api_key"] = gemini_keys[0] if gemini_keys else None

    env_yt = os.getenv("YOUTUBE_API_KEYS") or os.getenv("YOUTUBE_API_KEY")
    yt_keys = _parse_keys_list(env_yt) or _parse_keys_list(data.get("youtube_api_keys")) or _parse_keys_list(data.get("youtube_api_key"))
    data["youtube_api_keys"] = yt_keys
    data["youtube_api_key"] = yt_keys[0] if yt_keys else None

    config = AppConfig(**data)

    # Note: Automated runtime channel ownership verification via API is disabled per user instruction.
    return config
