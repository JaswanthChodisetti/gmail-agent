#!/usr/bin/env pytest
"""Tests for AI email classification engine.

Covers:
  1. Primary success  — keyword classifier identifies placements correctly
  2. Fallback success — Gemini disabled, keyword used for every email
  3. Complete failure — all providers down, still returns keyword result
"""
from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Ensure project root is on sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in os.sys.path:
    os.sys.path.insert(0, ROOT)

from shared.models import EmailCategory, Priority
from scripts.ai_engine import AIEngine, get_ai_engine, _provider_cache, _provider_last_check


def _clear_provider_cache():
    """Reset the singleton provider cache to avoid cross-test pollution."""
    _provider_cache.clear()
    _provider_last_check.clear()


@pytest.fixture
def engine():
    """Fresh engine with explicit env settings for testing."""
    _clear_provider_cache()
    with patch.dict(os.environ, {
        "GEMINI_API_KEY": "",          # No real key during tests
        "GEMINI_MODEL": "gemini-2.0-flash-lite",
        "CLASSIFIER_BACKEND": "auto",   # Try keyword, fallback Gemini
        "AI_MAX_RETRIES": "2",
    }):
        eng = AIEngine()
        yield eng


# ─── Test Data ───────────────────────────────────────────────────

EMAILS = [
    {
        "subject": "Offer Letter — Amazon SDE Dream Internship 2027",
        "body": "Congratulations! You have been selected for the Dream Internship...",
        "expected_category": EmailCategory.OFFER_LETTER.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Pre-Placement Talk: Microsoft — 15 Dec",
        "body": "Join us for the PPT on 15th December at Auditorium...",
        "expected_category": EmailCategory.PRE_PLACEMENT_TALK.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Assessment Link – Wipro Online Test Scheduled",
        "body": "Your online assessment is scheduled. Link: https://...",
        "expected_category": EmailCategory.ASSESSMENT_LINK.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Interview Schedule Set-1 — Deloitte",
        "body": "Your interview timings are 10:30 AM, Room 302...",
        "expected_category": EmailCategory.INTERVIEW_SCHEDULE.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Results Announced — ZS Associates Selection List",
        "body": "Congratulations! Your name appears on the selection list...",
        "expected_category": EmailCategory.RESULT_ANNOUNCEMENT.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Registration Open: Flipkart Placement Drive",
        "body": "Apply before 20 Dec. Last date to submit your application...",
        "expected_category": EmailCategory.REGISTRATION_LINK.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "GD/PI Schedule — Accenture",
        "body": "Group discussion and personal interview scheduled for...",
        "expected_category": EmailCategory.GD_PI_SCHEDULE.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Buy 2 Get 1 Free — Amazon Deals",
        "body": "Check out today's deals on electronics...",
        "expected_category": EmailCategory.OTHER.value,
        "expected_confidence_min": 0.0,
    },
    {
        "subject": "Placement Drive Announcement — Tata Motors",
        "body": "Tata Motors will visit campus on 18th December...",
        "expected_category": EmailCategory.PLACEMENT_DRIVE.value,
        "expected_confidence_min": 0.8,
    },
    {
        "subject": "Company Profile — Google",
        "body": "Learn more about Google's engineering culture...",
        "expected_category": EmailCategory.COMPANY_PROFILE.value,
        "expected_confidence_min": 0.8,
    },
]


# ─── Scenario 1: Primary Success (keyword works) ────────────────

class TestScenario1PrimarySuccess:
    """Keyword classifier correctly identifies all standard email types."""

    def test_keyword_identifies_offer_letter(self, engine):
        result = engine.classify(
            "Offer Letter — Amazon SDE Dream Internship 2027",
            "Congratulations you have been selected for dream internship",
        )
        assert result["classification"] == EmailCategory.OFFER_LETTER.value
        assert result["confidence"] >= 0.8
        assert result["engine"] == "keyword"
        assert result["priority"] in {p.value for p in Priority}
        assert result.get("extracted_data") is not None

    def test_keyword_identifies_pre_placement_talk(self, engine):
        result = engine.classify(
            "Pre-Placement Talk: Microsoft — 15 Dec",
            "Join us for the PPT on 15th December at main auditorium",
        )
        assert result["classification"] == EmailCategory.PRE_PLACEMENT_TALK.value
        assert result["confidence"] >= 0.8
        assert result["engine"] == "keyword"

    def test_keyword_identifies_assessment_link(self, engine):
        result = engine.classify(
            "Assessment Link – Wipro Online Test Scheduled",
            "Your online assessment is scheduled. Link: https://...",
        )
        assert result["classification"] == EmailCategory.ASSESSMENT_LINK.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_interview_schedule(self, engine):
        result = engine.classify(
            "Interview Schedule Set-1 — Deloitte",
            "Your interview timings are 10:30 AM, Room 302",
        )
        assert result["classification"] == EmailCategory.INTERVIEW_SCHEDULE.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_result_announcement(self, engine):
        result = engine.classify(
            "Results Announced — ZS Associates Selection List",
            "Congratulations! Your name appears on the selection list",
        )
        assert result["classification"] == EmailCategory.RESULT_ANNOUNCEMENT.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_registration_link(self, engine):
        result = engine.classify(
            "Registration Open: Flipkart Placement Drive",
            "Apply before 20 Dec. Last date to submit your application",
        )
        assert result["classification"] == EmailCategory.REGISTRATION_LINK.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_gd_pi(self, engine):
        result = engine.classify(
            "GD/PI Schedule — Accenture",
            "Group discussion and personal interview scheduled for",
        )
        assert result["classification"] == EmailCategory.GD_PI_SCHEDULE.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_placement_drive(self, engine):
        result = engine.classify(
            "Placement Drive Announcement — Tata Motors",
            "Tata Motors will visit campus on 18th December",
        )
        assert result["classification"] == EmailCategory.PLACEMENT_DRIVE.value
        assert result["confidence"] >= 0.8

    def test_keyword_identifies_company_profile(self, engine):
        result = engine.classify(
            "Company Profile — Google",
            "Learn more about Google's engineering culture",
        )
        assert result["classification"] == EmailCategory.COMPANY_PROFILE.value
        assert result["confidence"] >= 0.8

    def test_keyword_returns_other_for_spam(self, engine):
        result = engine.classify(
            "Buy 2 Get 1 Free — Amazon Deals",
            "Check out today's deals on electronics",
        )
        assert result["classification"] == EmailCategory.OTHER.value
        # Spam gets low confidence since it wasn't classified by any rule
        assert result["confidence"] < 0.5
        assert result["engine"] == "keyword"

    def test_all_standard_emails_correctly_classified(self, engine):
        """Run every test email through keyword classifier."""
        passed = 0
        failures = []
        for i, e in enumerate(EMAILS):
            r = engine.classify(e["subject"], e["body"])
            ok = r["classification"] == e["expected_category"]
            if ok and r["confidence"] >= e["expected_confidence_min"]:
                passed += 1
            else:
                failures.append({
                    "index": i,
                    "subject": e["subject"],
                    "expected": e["expected_category"],
                    "got": r["classification"],
                    "confidence": r["confidence"],
                })
        assert passed == len(EMAILS), (
            f"{len(failures)}/{len(EMAILS)} emails misclassified: "
            f"{json.dumps(failures, indent=2)}"
        )

    def test_result_has_required_fields(self, engine):
        result = engine.classify("Offer Letter — Test Company", "You have been selected")
        required_keys = {"classification", "priority", "extracted_data", "confidence", "engine"}
        assert required_keys.issubset(result.keys()), f"Missing keys: {required_keys - result.keys()}"
        assert isinstance(result["extracted_data"], dict)
        assert isinstance(result["confidence"], float)
        assert result["engine"] == "keyword"


# ─── Scenario 2: Fallback Success (Gemini disabled → keyword used) ─

class TestScenario2FallbackSuccess:
    """When Gemini is unavailable, keyword classifier provides correct fallback."""

    def test_classify_async_uses_keyword_when_gemini_disabled(self, engine):
        """With no API key and backend=auto, async path should still return keyword result."""
        result = asyncio.run(engine.classify_async("Offer Letter — Test", "You were selected"))
        assert result["classification"] == EmailCategory.OFFER_LETTER.value
        assert result["engine"] == "keyword"
        assert "fallback_reason" not in result or result.get("fallback_reason") in (
            "gemini_unavailable_cached", "gemini_failed_no_key", None
        )

    def test_classify_async_handles_permission_denied_gracefully(self, engine):
        """Simulate Gemini returning 403 PERMISSION_DENIED — should fall back to keyword."""
        fake_resp = MagicMock()
        fake_resp.status_code = 403
        fake_resp.json.return_value = {
            "error": {
                "code": 403,
                "message": "Permission denied on the service.",
                "status": "PERMISSION_DENIED",
            }
        }
        fake_resp.text = json.dumps(fake_resp.json.return_value)

        # Use an ambiguous subject so keyword won't short-circuit;
        # Gemini would normally be tried, but ping returns 403 → stays keyword.
        with patch("scripts.ai_engine._provider_cache", {}), \
             patch("scripts.ai_engine._provider_last_check", {}), \
             patch("httpx.AsyncClient.get", new=AsyncMock(return_value=fake_resp)):
            result = asyncio.run(
                engine.classify_async("Regarding your application progress", "")
            )
            assert result["classification"] == EmailCategory.OTHER.value
            assert result["engine"] == "keyword"

    def test_classify_async_handles_quota_exhaustion(self, engine):
        """429 with 'per day' should not retry, should fall back immediately."""
        quota_body = json.dumps({
            "error": {
                "code": 429,
                "message": "Resource has been exhausted (e.g. check quota).",
                "status": "RESOURCE_EXHAUSTED",
                "details": [{"@type": "type.googleapis.com/google.rpc.Help",
                             "links": [{"description": "Quota"}]}],
            }
        })
        fake_resp = MagicMock()
        fake_resp.status_code = 429
        fake_resp.json.return_value = json.loads(quota_body)
        fake_resp.text = quota_body

        with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=fake_resp)):
            result = asyncio.run(
                engine.classify_async("Test Subject", "Test body")
            )
            # Should NOT keep retrying daily quota — should fall back
            assert result["engine"] in ("keyword", "gemini_failed_fallback_to_keyword")

    def test_classify_async_backend_keyword_skips_gemini(self, engine):
        """When CLASSIFIER_BACKEND=keyword, Gemini is never attempted."""
        engine.backend_mode = "keyword"
        with patch.object(engine, '_is_gemini_available') as mock_avail:
            result = asyncio.run(
                engine.classify_async("Offer Letter — TCS", "Selected for internship")
            )
            mock_avail.assert_not_called()  # Gemini never probed
            assert result["classification"] == EmailCategory.OFFER_LETTER.value
            assert result["engine"] == "keyword"

    def test_classify_async_gemini_success(self, engine):
        """When Gemini succeeds, its result should be used (with normalization)."""
        gemini_json = json.dumps({
            "classification": "Offer Letter",
            "priority": "CRITICAL",
            "extracted_data": {
                "company_name": "Google",
                "role": "SDE Intern",
                "location": "Bangalore",
                "deadline": None,
            },
            "confidence": 0.95,
        })
        fake_get_resp = MagicMock()
        fake_get_resp.status_code = 200
        # Ping needs to say "available" so _is_gemini_available caches True
        fake_get_resp.json.return_value = {"model": "gemini-2.0-flash-lite"}

        fake_post_resp = MagicMock()
        fake_post_resp.status_code = 200
        fake_post_resp.json.return_value = {
            "candidates": [{
                "content": {"parts": [{"text": gemini_json}]}
            }]
        }

        # Override api_key so we don't hit the empty-key guard
        engine.api_key = "fake-key-for-test"

        # Use an ambiguous subject that the keyword classifier rates LOW,
        # forcing classify_async to escalate to Gemini instead of returning early.
        with patch("scripts.ai_engine._provider_cache", {}), \
             patch("scripts.ai_engine._provider_last_check", {}), \
             patch("httpx.AsyncClient.get", new=AsyncMock(return_value=fake_get_resp)), \
             patch("httpx.AsyncClient.post", new=AsyncMock(return_value=fake_post_resp)):
            result = asyncio.run(
                engine.classify_async("Application update from your recruiter", "Please review your profile")
            )
            assert result["classification"] == EmailCategory.OFFER_LETTER.value
            assert result["priority"] == Priority.CRITICAL.value
            assert result["engine"] == "gemini"
            assert result["confidence"] >= 0.7
            assert result["extracted_data"]["company_name"] == "Google"

    def test_classify_async_returns_complete_dict_on_gemini_failure(self, engine):
        """Even when Gemini crashes, we get a complete classification dict."""
        async def raise_error(*args, **kwargs):
            raise ConnectionRefusedError("Connection refused")

        engine.api_key = "fake-key"

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=raise_error)):
            result = asyncio.run(
                engine.classify_async("Random email", "Something random")
            )
            # Must have required keys even on total failure
            assert "classification" in result
            assert "priority" in result
            assert "confidence" in result
            assert "engine" in result


# ─── Scenario 3: Complete Failure (all providers down) ──────────

class TestScenario3CompleteFailure:
    """When every provider fails, the system still returns a valid (safe) classification."""

    def test_empty_subject_returns_other(self, engine):
        result = engine.classify("", "")
        assert result["classification"] == EmailCategory.OTHER.value
        assert result["engine"] == "keyword"

    def test_malformed_input_handled(self, engine):
        result = engine.classify(None, None)
        # Should not crash
        assert "classification" in result

    def test_async_empty_subject(self, engine):
        result = asyncio.run(engine.classify_async("", ""))
        assert "classification" in result
        assert result["engine"] in ("keyword", "gemini_failed_fallback_to_keyword")


# ─── Utility / Edge Cases ───────────────────────────────────────

class TestEdgeCases:
    """Edge cases and robustness checks."""

    def test_normalize_category_handles_synonyms(self, engine):
        """Invalid categories from Gemini get fuzzy-matched."""
        mapped = AIEngine._normalize_category("interview scheduling")
        assert mapped == EmailCategory.INTERVIEW_SCHEDULE.value

        mapped = AIEngine._normalize_category("gd/pi")
        assert mapped == EmailCategory.GD_PI_SCHEDULE.value

        mapped = AIEngine._normalize_category("unknown stuff")
        assert mapped == EmailCategory.OTHER.value

    def test_normalize_priority_defaults_to_medium(self):
        assert AIEngine._normalize_priority("CRITICAL") == Priority.CRITICAL.value
        assert AIEngine._normalize_priority("HIGH") == Priority.HIGH.value
        assert AIEngine._normalize_priority("URGENT") == Priority.MEDIUM.value  # defaults

    def test_is_valid_classification_checks_types(self):
        good = {
            "classification": "Offer Letter",
            "priority": "CRITICAL",
            "confidence": 0.8,
        }
        assert AIEngine._is_valid_classification(good) is True

        bad_cats = {
            "classification": "NotARealCategory",
            "priority": "CRITICAL",
            "confidence": 0.8,
        }
        assert AIEngine._is_valid_classification(bad_cats) is False

        bad_conf = {
            "classification": "Offer Letter",
            "priority": "CRITICAL",
            "confidence": -1.0,
        }
        assert AIEngine._is_valid_classification(bad_conf) is False

        missing_pri = {
            "classification": "Offer Letter",
            "confidence": 0.8,
        }
        assert AIEngine._is_valid_classification(missing_pri) is False

    def test_ping_gemini_without_api_key_returns_false(self, engine):
        """Empty API key should surface as unavailable."""
        engine.api_key = ""
        result = asyncio.run(engine._is_gemini_available())
        assert result is False


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
