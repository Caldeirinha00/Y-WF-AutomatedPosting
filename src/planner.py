"""LLM-based clip selection planner with strict schema validation and retries."""

import json
import logging
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator
from src.rotator import KeyRotator

logger = logging.getLogger(__name__)


class PlannedClip(BaseModel):
    """Schema for an individual planned short clip."""

    start: float = Field(..., ge=0.0, description="Start time in seconds")
    end: float = Field(..., ge=0.0, description="End time in seconds")
    hook: str = Field(..., min_length=3, max_length=100, description="Catchy hook/title for the Short")
    score: float = Field(1.0, ge=0.0, le=1.0, description="Retention and viral potential score (0 to 1)")

    @model_validator(mode="after")
    def validate_duration(self) -> "PlannedClip":
        duration = self.end - self.start
        if duration < 19.99 or duration > 59.01:
            raise ValueError(f"Clip duration ({duration:.2f}s) must be between 20.0s and 59.0s.")
        return self


class PlannerOutput(BaseModel):
    """Container schema for the planner's selected clips."""

    clips: List[PlannedClip] = Field(..., min_length=1, description="Chronological list of short clips")

    @model_validator(mode="after")
    def validate_chronological_order(self) -> "PlannerOutput":
        for i in range(1, len(self.clips)):
            prev_end = self.clips[i - 1].end
            curr_start = self.clips[i].start
            if curr_start < prev_end - 0.5:  # allow negligible overlap margin
                raise ValueError(
                    f"Clips must be strictly chronological. Clip {i + 1} starts at {curr_start:.2f}s "
                    f"before previous clip ends at {prev_end:.2f}s."
                )
        return self


def parse_and_validate_plan(raw_json_str: str) -> PlannerOutput:
    """Parses raw LLM string output and validates against schema and chronological rules."""
    cleaned = raw_json_str.strip()
    # Strip markdown code blocks if present
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    data = json.loads(cleaned)
    if isinstance(data, list):
        data = {"clips": data}
    return PlannerOutput(**data)


class ClipPlanner:
    """Orchestrates clip planning using LLM with validation and retry loop."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        api_keys: Optional[List[str]] = None,
        model: str = "gemini-2.5-flash",
    ) -> None:
        keys: List[str] = []
        if api_keys:
            keys.extend(api_keys)
        elif api_key:
            keys.append(api_key)

        self.rotator = KeyRotator(keys, name="Gemini")
        self.model = model

    @property
    def api_key(self) -> Optional[str]:
        return self.rotator.get_current_key()

    def build_prompt(
        self,
        transcript_text: str,
        scene_cuts: List[float],
        min_duration: float = 20.0,
        max_duration: float = 59.0,
    ) -> str:
        cuts_summary = ", ".join(f"{c:.1f}s" for c in scene_cuts[:50])
        return f"""You are an elite video editor creating a sequential series of YouTube Shorts from a full-length video.
Analyze the following transcript with timestamps and detected visual scene cuts.

REQUIREMENTS:
1. Select strong, cohesive segments for YouTube Shorts.
2. Each clip MUST be between {min_duration:.0f}s and {max_duration:.0f}s in length.
3. Every clip MUST start at the beginning of a complete sentence and end on a natural pause/sentence conclusion.
4. Clips MUST be strictly chronological covering the video as Part 1, Part 2, etc. No temporal overlap.
5. Provide a captivating hook (3-10 words) for each clip.
6. Return ONLY a valid JSON object matching the schema below, without any markdown formatting or extra commentary.

SCHEMA:
{{
  "clips": [
    {{
      "start": <float seconds>,
      "end": <float seconds>,
      "hook": "<short punchy hook>",
      "score": <float 0.0 to 1.0>
    }}
  ]
}}

DETECTED SCENE CUTS (use near these timestamps for clean cuts):
[{cuts_summary}]

TRANSCRIPT:
{transcript_text}
"""

    def plan_clips(
        self,
        transcript_text: str,
        scene_cuts: List[float],
        max_retries: int = 3,
    ) -> List[Dict[str, Any]]:
        """Invokes LLM with retry loop on validation failure."""
        prompt = self.build_prompt(transcript_text, scene_cuts)
        last_error = None

        for attempt in range(1, max_retries + 1):
            try:
                raw_response = self._call_llm(prompt)
                plan = parse_and_validate_plan(raw_response)
                logger.info(
                    "Clip planning succeeded",
                    extra={"attempt": attempt, "clip_count": len(plan.clips)},
                )
                return [clip.model_dump() for clip in plan.clips]
            except Exception as e:
                last_error = e
                logger.warning(
                    f"Clip planning validation failed on attempt {attempt}/{max_retries}: {e}",
                    extra={"attempt": attempt, "error": str(e)},
                )
                # Append error feedback for next retry
                prompt += f"\n\nPREVIOUS ATTEMPT FAILED WITH ERROR: {e}\nPlease fix and return valid JSON matching all constraints."

        raise ValueError(f"Failed to generate valid clip plan after {max_retries} attempts: {last_error}")

    def _call_llm(self, prompt: str) -> str:
        """Calls Gemini API with automatic key rotation on quota or rate limit errors."""
        if self.rotator.total_keys == 0:
            # Fallback mock generator for offline testing or dry-run without key
            logger.info("No LLM API keys configured; generating deterministic mock plan for testing.")
            return json.dumps(
                {
                    "clips": [
                        {"start": 5.0, "end": 35.0, "hook": "The Beginning of Everything", "score": 0.95},
                        {"start": 40.0, "end": 75.0, "hook": "The Critical Turning Point", "score": 0.88},
                    ]
                }
            )

        attempts = max(1, self.rotator.total_keys)
        last_exc = None

        for attempt in range(attempts):
            active_key = self.rotator.get_current_key()
            try:
                from google import genai
                client = genai.Client(api_key=active_key)
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
                return response.text
            except ImportError:
                import google.generativeai as legacy_genai
                legacy_genai.configure(api_key=active_key)
                model = legacy_genai.GenerativeModel(self.model)
                resp = model.generate_content(prompt)
                return resp.text
            except Exception as e:
                err_msg = str(e).lower()
                is_quota = any(q in err_msg for q in ["quota", "429", "resource_exhausted", "rate limit", "exhausted"])
                last_exc = e
                if is_quota and self.rotator.total_keys > 1:
                    self.rotator.rotate_key(f"Excesso de quota/rate limit: {e}")
                    continue
                raise

        raise RuntimeError(f"All configured Gemini API keys exhausted or failed: {last_exc}")
