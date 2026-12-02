"""Thread-safe API key rotation mechanism with quota awareness and key masking."""

import logging
import threading
from typing import List, Optional

logger = logging.getLogger(__name__)


def mask_key(key: str) -> str:
    """Masks an API key to safely display in logs (e.g. AIza****1234)."""
    if not key:
        return "None"
    clean = key.strip()
    if len(clean) <= 8:
        return "****"
    return f"{clean[:4]}****{clean[-4:]}"


class KeyRotator:
    """Manages a pool of API keys and cycles to the next one upon quota/rate limits."""

    def __init__(self, keys: Optional[List[str]] = None, name: str = "API") -> None:
        self.name = name
        self.keys: List[str] = [k.strip() for k in (keys or []) if k and k.strip()]
        self._index: int = 0
        self._lock = threading.Lock()

    @property
    def total_keys(self) -> int:
        return len(self.keys)

    def get_current_key(self) -> Optional[str]:
        """Returns the currently active key or None if pool is empty."""
        with self._lock:
            if not self.keys:
                return None
            return self.keys[self._index % len(self.keys)]

    def rotate_key(self, reason: str = "") -> Optional[str]:
        """Cycles to the next key in the pool and returns it."""
        with self._lock:
            if not self.keys:
                return None

            prev_key = self.keys[self._index % len(self.keys)]
            self._index = (self._index + 1) % len(self.keys)
            next_key = self.keys[self._index % len(self.keys)]

            reason_str = f" Motivo: {reason}" if reason else ""
            logger.warning(
                "[%s Rotator] A ciclar chave de %s para %s.%s",
                self.name,
                mask_key(prev_key),
                mask_key(next_key),
                reason_str,
            )
            return next_key
