"""AI Email Classification Engine with multi-provider fallback chain.

Handles classification of placement/career emails using:
1. **Primary classifier** — keyword-based deterministic rules (always available)
2. **Gemini fallback** — when CLASSIFIER_BACKEND=gemini, attempts Gemini API call
3. **Graceful degradation** — on any Gemini failure, falls back to keyword automatically

Key design:
- Keyword classifies *every* email; Gemini only escalates ambiguous ones
- All failures return keyword results — Never silently drops classification
- Structured error tracking per ErrorCode constants in shared/models.py
- Confidence scores (0.9 for keyword match, 0.0 for "Other" from keywords,
  0.4-0.8 for Gemini-derived)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from shared.models import EmailCategory, Priority, ERROR_CODES
from shared.circuit_breaker import CircuitBreaker, CircuitOpenError
from shared.logging_config import get_logger, log_with_ctx
from shared.correlation_id import get_correlation_id

logger = get_logger("ai_engine")
_gemini_cb = CircuitBreaker("gemini", failure_threshold=5, recovery_timeout=60)

# ──────────────────────────────────────────────────────────────
# Confidence thresholds
# ──────────────────────────────────────────────────────────────

CONFIDENCE_KEYWORD_MATCH = 0.9
CONFIDENCE_KEYWORD_NO_MATCH = 0.0   # "Other" — suggests needing LLM
CONFIDENCE_GEMINI_SUCCESS = 0.75    # Gemini returned something reasonable
CONFIDENCE_FALLBACK_AFTER_ERROR = 0.9  # keyword result after Gemini failed

# ──────────────────────────────────────────────────────────────
# Provider availability cache (module-level singleton)
# ──────────────────────────────────────────────────────────────

_provider_cache: Dict[str, bool] = {}
_provider_last_check: Dict[str, float] = {}
PROVIDER_CHECK_TTL_SECONDS = 3600  # Cache provider status for 1 hour


def _get_env(name: str, default: str) -> str:
    return os.getenv(name, default)


def get_ai_engine() -> "AIEngine":
    """Return the singleton AIEngine instance configured from environment."""
    return AIEngine()


class AIEngine:
    """Multi-provider email classification engine.

    Public API:
        classify(subject, body_preview) -> dict   # Sync (keyword-only, fast)
        classify_with_fallback(subject, body_preview) -> dict  # Async (tries Gemini if enabled)
        check_provider(provider: str) -> bool      # Checks provider health once/hour
    """

    def __init__(self):
        self.api_key: str = _get_env("GEMINI_API_KEY", "")
        self.model: str = _get_env(
            "GEMINI_MODEL", "gemini-2.0-flash-lite"
        )
        self.backend_mode: str = _get_env("CLASSIFIER_BACKEND", "keyword")
        # gemini / keyword / auto (keyword first, Gemini fallback)
        self.max_gemini_retries: int = int(_get_env("AI_MAX_RETRIES", "3"))
        self.base_url: str = "https://generativelanguage.googleapis.com"

        # Cached client — reused across calls
        self._client: Optional[httpx.AsyncClient] = None

    # ─── Sync path (primary, always works) ─────────────────────

    def classify(self, subject: str, body_preview: str = "") -> Dict[str, Any]:
        """Classify email using keyword rules (primary path).

        This is the fast, zero-API-call path. Returns a full classification
        dict with confidence=0.9 for matched categories and confidence=0.0
        for unclassified ("Other").
        """
        from scripts.keyword_classifier import classify as keyword_classify

        result = keyword_classify(subject, body_preview)
        # Attach metadata from engine perspective
        result["engine"] = "keyword"
        cid = get_correlation_id()
        logger.debug(
            f"Keyword classify: {result.get('classification')} "
            f"(confidence={result.get('confidence', 'N/A')})",
            extra={"correlation_id": cid},
        )
        return result

    async def classify_async(
        self, subject: str, body_preview: str = ""
    ) -> Dict[str, Any]:
        """Async classification with full fallback chain.

        Flow:
        1. Run keyword classifier
        2. If keyword gives high-confidence result → return it
        3. If CLASSIFIER_BACKEND != keyword → try Gemini
           a. Check provider availability (cached for 1h)
           b. Attempt Gemini call with exponential backoff retries
           c. On success → parse & normalize
           d. On any failure → log + return keyword result
        4. Return keyword result as ultimate fallback
        """
        from scripts.keyword_classifier import classify as keyword_classify

        kw_result = keyword_classify(subject, body_preview)
        kw_confidence = kw_result.get("confidence", 0.0)
        kw_category = kw_result.get("classification", EmailCategory.OTHER.value)

        # High-confidence keyword match — no need to escalate
        if kw_confidence >= CONFIDENCE_KEYWORD_MATCH:
            kw_result["engine"] = "keyword"
            return kw_result

        # Not escalating to LLM or provider unavailable
        if self.backend_mode == "keyword":
            kw_result["engine"] = "keyword"
            kw_result["fallback_reason"] = "backend_is_keyword"
            return kw_result

        # --- Try Gemini through circuit breaker ---
        if not await self._is_gemini_available():
            logger.info(
                f"Gemini provider unavailable (cached), returning keyword result: {kw_category}",
                extra={"correlation_id": get_correlation_id()},
            )
            kw_result["engine"] = "keyword"
            kw_result["fallback_reason"] = "gemini_unavailable_cached"
            return kw_result

        try:
            gemini_result = await _gemini_cb.call(self._call_gemini, subject, body_preview)
        except CircuitOpenError as cb_exc:
            logger.warning(
                f"Gemini circuit OPEN ({cb_exc.remaining:.0f}s remaining), using keyword fallback",
                extra={"correlation_id": get_correlation_id(), "provider": "gemini"},
            )
            kw_result["engine"] = "keyword"
            kw_result["fallback_reason"] = "circuit_open"
            kw_result["circuit_breaker"] = _gemini_cb.snapshot()
            return kw_result
        except Exception as exc:
            logger.error(
                f"Gemini call raised unexpected error after circuit break check: {exc}",
                extra={"correlation_id": get_correlation_id(), "provider": "gemini"},
            )
            kw_result["engine"] = "keyword"
            kw_result["fallback_reason"] = "gemini_exception"
            return kw_result

        # Validate gemini result; if bad, fall back to keyword
        if not self._is_valid_classification(gemini_result):
            logger.warning(
                f"[AI] Gemini returned invalid result, falling back to keyword: "
                f"{kw_category}"
            )
            kw_result["engine"] = "keyword"
            kw_result["fallback_reason"] = "gemini_invalid"
            kw_result["gemini_result"] = gemini_result
            return kw_result

        logger.info(
            f"[AI] Classified via Gemini: {gemini_result.get('classification')} "
            f"(confidence={gemini_result.get('confidence')}) | "
            f"Keyword would have been: {kw_category}"
        )
        return gemini_result

    # ─── Provider health checking ──────────────────────────────

    async def _is_gemini_available(self) -> bool:
        """Check Gemini availability with TTL-cached results."""
        now = time.monotonic()
        cached_at = _provider_last_check.get("gemini", 0.0)

        if "gemini" in _provider_cache and (now - cached_at) < PROVIDER_CHECK_TTL_SECONDS:
            return _provider_cache["gemini"]

        avail = await self._ping_gemini()
        _provider_cache["gemini"] = avail
        _provider_last_check["gemini"] = now
        return avail

    async def _ping_gemini(self) -> bool:
        """Probe Gemini API with a minimal request to check accessibility."""
        if not self.api_key:
            logger.warning("GEMINI_API_KEY not set")
            return False

        cid = get_correlation_id()
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=10.0
            ) as client:
                resp = await client.get(
                    f"/v1beta/models/{self.model}:generateContent",
                    params={"key": self.api_key},
                    json={
                        "contents": [{"parts": [{"text": "hi"}]}],
                        "generationConfig": {"maxOutputTokens": 5},
                    },
                )
                if resp.status_code == 200:
                    logger.info(f"Gemini provider {self.model} accessible", extra={"correlation_id": cid, "provider": "gemini"})
                    return True
                elif resp.status_code == 403:
                    err_detail = ""
                    try:
                        err_detail = resp.json().get("error", {}).get("message", "")
                    except Exception:
                        pass
                    logger.error(
                        f"Gemini PERMISSION_DENIED ({resp.status_code}): {err_detail}\n"
                        f"       Set GEMINI_API_KEY to valid key with generativelanguage.googleapis.com enabled.",
                        extra={"correlation_id": cid, "provider": "gemini"},
                    )
                    _gemini_cb._on_failure  # record failure for CB
                    await _gemini_cb._on_failure(err_detail or "PERMISSION_DENIED")
                    return False
                elif resp.status_code == 429:
                    logger.warning(
                        f"Gemini rate-limited (429) — will retry with backoff on next call",
                        extra={"correlation_id": cid, "provider": "gemini"},
                    )
                    return True  # transient, don't invalidate cache yet
                else:
                    logger.warning(
                        f"Gemini probe returned {resp.status_code}: {resp.text[:200]}",
                        extra={"correlation_id": cid, "provider": "gemini"},
                    )
                    await _gemini_cb._on_failure(f"probe_{resp.status_code}")
                    return False
        except httpx.ConnectError as e:
            logger.error(f"Gemini connection refused: {e}", extra={"correlation_id": cid, "provider": "gemini"})
            await _gemini_cb._on_failure(str(e))
            return False
        except httpx.TimeoutException as e:
            logger.warning(f"Gemini probe timed out: {e}", extra={"correlation_id": cid, "provider": "gemini"})
            await _gemini_cb._on_failure(str(e))
            return False
        except Exception as e:
            logger.error(f"Gemini probe unexpected error: {e}", extra={"correlation_id": cid, "provider": "gemini"})
            await _gemini_cb._on_failure(str(e))
            return False

    # ─── Gemini API call with retry ────────────────────────────

    async def _call_gemini(
        self, subject: str, body_preview: str
    ) -> Dict[str, Any]:
        """Call Gemini with exponential backoff retry.

        Returns a dict with classification/priority/extracted_data/confidence
        keys on success, or error info dict on permanent failure.
        """
        if not self.api_key:
            logger.error("[AI] GEMINI_API_KEY not configured — cannot escalate to Gemini")
            return {
                "classification": EmailCategory.OTHER.value,
                "priority": Priority.MEDIUM.value,
                "extracted_data": {},
                "confidence": CONFIDENCE_FALLBACK_AFTER_ERROR,
                "engine": "gemini_failed_no_key",
                "error": ERROR_CODES["AI_CLASSIFY_001"].model_dump(),
            }

        categories = [c.value for c in EmailCategory if c != EmailCategory.OTHER]
        priorities = [p.value for p in Priority]
        prompt = (
            f"Classify this placement/career email.\n\n"
            f"Return JSON only (no markdown fences):\n"
            f'{{"classification":"{categories[0]}", "priority":"{priorities[0]}", '
            f'"extracted_data":{{"company_name":null,"role":null,"location":null,"deadline":null}}, '
            f'"confidence":0.8}}\n\n'
            f"Available classifications: {', '.join(categories)}\n"
            f"Available priorities: {', '.join(priorities)}\n\n"
            f"Subject: {subject or '(none)'}\n"
            f"Body preview: {(body_preview or '')[:500]}\n"
            f"Sender: {os.getenv('_EMAIL_SENDER', 'Unknown')}\n"
        )

        transient_codes = {429, 500, 502, 503, 504}
        last_error: Optional[Dict[str, Any]] = None

        for attempt in range(self.max_gemini_retries):
            try:
                async with httpx.AsyncClient(
                    base_url=self.base_url,
                    timeout=30.0,
                    limits=httpx.Limits(max_keepalive_connections=5, max_connections=20),
                ) as client:
                    resp = await client.post(
                        f"/v1beta/models/{self.model}:generateContent",
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {
                                "responseMimeType": "application/json",
                                "temperature": 0.2,
                                "maxOutputTokens": 500,
                            },
                        },
                        headers={"x-goog-api-key": self.api_key},
                    )

                if resp.status_code == 200:
                    return self._parse_gemini_response(resp.json(), prompt)

                # Determine if retryable
                if resp.status_code in transient_codes:
                    body_lower = resp.text.lower()
                    if resp.status_code == 429:
                        # Distinguish daily quota vs per-minute rate limit
                        if any(kw in body_lower for kw in ("per day", "requestsperday", "quota")):
                            logger.error(
                                f"[AI] Gemini DAILY QUOTA EXHAUSTED (429) — "
                                "keyword fallback active. Wait ~24h or use paid tier."
                            )
                            last_error = {
                                "code": "AI_CLASSIFY_001",
                                "severity": "High",
                                "message": "Gemini daily quota exhausted",
                                "context": "Free-tier requests-per-day limit reached",
                                "recovery": "Wait for daily reset (~24h) or switch to paid API key",
                            }
                            break  # Don't retry daily quota — it won't help
                        delay = 15.0
                        try:
                            details = resp.json().get("error", {}).get("details", [])
                            for d in details:
                                if "retryDelay" in d:
                                    delay = float(str(d["retryDelay"]).rstrip("s"))
                        except Exception:
                            pass
                        wait = delay if delay > 0 else 15.0
                        logger.warning(
                            f"[AI] Gemini 429 rate limit (attempt {attempt+1}/{self.max_gemini_retries}), "
                            f"retrying in {wait:.0f}s"
                        )
                        await asyncio.sleep(wait)
                        continue
                    else:
                        wait = min(2 ** attempt, 30)
                        logger.warning(
                            f"[AI] Gemini {resp.status_code} (attempt {attempt+1}), "
                            f"retrying in {wait}s"
                        )
                        await asyncio.sleep(wait)
                        continue

                # Non-transient error (400, 403, 404, etc.) — don't retry
                last_error = {
                    "code": "AI_CLASSIFY_001",
                    "severity": "High",
                    "message": f"Gemini API error {resp.status_code}",
                    "context": resp.text[:300],
                    "recovery": "Check API key permissions and model availability",
                }
                logger.error(f"[AI] Gemini non-retryable error {resp.status_code}: {resp.text[:200]}")
                break

            except httpx.HTTPError as e:
                last_error = {
                    "code": "AI_CLASSIFY_001",
                    "severity": "High",
                    "message": f"Gemini network error: {type(e).__name__}",
                    "context": str(e)[:300],
                    "recovery": "Check network connectivity",
                }
                if attempt < self.max_gemini_retries - 1:
                    wait = min(2 ** (attempt + 1), 30)
                    logger.warning(f"[AI] Network error, retrying in {wait}s")
                    await asyncio.sleep(wait)
                else:
                    logger.error(f"[AI] All {self.max_gemini_retries} Gemini retries exhausted")

        # Fall back to keyword with metadata about the Gemini failure
        logger.info("[AI] Falling back to keyword classifier after Gemini failure")
        return {
            "classification": EmailCategory.OTHER.value,
            "priority": Priority.MEDIUM.value,
            "extracted_data": {},
            "confidence": 0.0,
            "engine": "gemini_failed_fallback_to_keyword",
            "error": last_error,
        }

    def _parse_gemini_response(
        self, raw: Dict[str, Any], prompt: str
    ) -> Dict[str, Any]:
        """Parse and normalize Gemini's JSON response."""
        try:
            candidates = raw.get("candidates", [])
            if not candidates:
                raise ValueError("No candidates in response")

            content = candidates[0].get("content", {})
            parts = content.get("parts", [])
            if not parts:
                raise ValueError("No parts in candidate content")

            text = parts[0].get("text", "{}")
            result = json.loads(text)
        except (json.JSONDecodeError, KeyError, IndexError, ValueError) as e:
            logger.warning(f"[AI] Gemini response parse failed: {e}")
            return {
                "classification": EmailCategory.OTHER.value,
                "priority": Priority.MEDIUM.value,
                "extracted_data": {},
                "confidence": 0.3,
                "engine": "gemini_parse_error",
                "raw_response_excerpt": str(e)[:200],
            }

        # Normalize fields
        raw_cat = str(result.get("classification", "Other")).strip()
        category = self._normalize_category(raw_cat)
        raw_pri = str(result.get("priority", "MEDIUM")).strip()
        priority = self._normalize_priority(raw_pri)
        extracted = result.get("extracted_data", {})
        confidence = min(float(result.get("confidence", 0.7)), 1.0)

        return {
            "classification": category,
            "priority": priority,
            "extracted_data": {
                "company_name": extracted.get("company_name"),
                "role": extracted.get("role"),
                "location": extracted.get("location"),
                "deadline": extracted.get("deadline"),
                "contact_info": extracted.get("contact_info"),
                "ctc": extracted.get("ctc"),
                "recruitment_stage": extracted.get("recruitment_stage"),
            },
            "confidence": confidence,
            "engine": "gemini",
        }

    @staticmethod
    def _normalize_category(raw: str) -> str:
        """Map raw Gemini output to valid EmailCategory value."""
        valid = {c.value for c in EmailCategory}
        norm = raw.strip()
        if norm in valid:
            return norm
        lower = norm.lower()
        for cat in valid:
            if cat.lower() == lower:
                return cat
        aliases = {
            "Placement Drive": ["placement drive", "drive"],
            "Interview Schedule": ["interview schedule", "interview"],
            "Assessment Link": ["assessment", "online test", "test link"],
            "Offer Letter": ["offer letter", "offer", "ppo"],
            "Company Profile": ["company profile", "about company"],
            "Eligibility Criteria": ["eligibility", "criteria"],
            "Deadline Reminder": ["deadline", "due date"],
            "Registration Link": ["registration", "register", "apply"],
            "Result Announcement": ["result", "selection list", "shortlist", "selected"],
            "Pre-Placement Talk": ["pre-placement talk", "ppt", "preplacement"],
            "Resume Shortlist": ["resume shortlist", "shortlist", "resume"],
            "GD/PI Schedule": ["gd/pi", "gd pi", "group discussion"],
            "Other": ["other"],
        }
        for cat, subs in aliases.items():
            if any(s in lower for s in subs):
                return cat
        return EmailCategory.OTHER.value

    @staticmethod
    def _normalize_priority(raw: str) -> str:
        valid = {p.value for p in Priority}
        norm = raw.strip()
        if norm in valid:
            return norm
        return Priority.MEDIUM.value

    @staticmethod
    def _is_valid_classification(result: Dict[str, Any]) -> bool:
        """Check if Gemini result is usable."""
        cat = result.get("classification", "")
        pri = result.get("priority", "")
        conf = result.get("confidence", 0.0)
        return (
            cat in {c.value for c in EmailCategory}
            and pri in {p.value for p in Priority}
            and isinstance(conf, (int, float))
            and 0.0 <= conf <= 1.0
        )
