"""Deterministic keyword/rule classifier for placement emails.

Primary classifier for the Gmail Agent pipeline: no API calls, no quota,
instant and transparent. Rules were mined from VIT CDC placement mail
patterns (selection lists, offers, registrations, PPTs, online tests).

Each rule is (category, phrases, priority). Rules are evaluated in order —
specific phrases first — and the FIRST match wins, so e.g. "pre-placement
talk" beats "online test" when a PPT email also mentions its online test.

If nothing matches, returns "Other" with needs_llm=True so the caller may
optionally escalate to Gemini (off by default).
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime

from shared.models import EmailCategory, Priority


# Ordered rules: specific-first. Phrases are matched case-insensitively
# against subject + body preview.
_RULES: List[Tuple[EmailCategory, List[str], Priority]] = [
    # Offer Letter - must come before Result Announcement (specific keywords)
    (EmailCategory.OFFER_LETTER,
     ["offer letter", "regular offer", "core offer", "dream offer",
      "super dream offer", "job offer", "ppo offer", "offer of employment",
      "internship offer", "dream internship offer", "core offer -",
      " dream offer", " super dream offer", "offer -", "offer is -"],
     Priority.CRITICAL),
    # PPT: "pre-placement talk" often co-occurs with "online test" / "interview"
    (EmailCategory.PRE_PLACEMENT_TALK,
     ["pre-placement talk", "preplacement talk", "pre placement talk",
      "pre-placement session", " ppt ", "ppt &", "ppt and",
      "ppt scheduled", "ppt is scheduled", "ppt reminder"],
     Priority.HIGH),
    # Results / selection lists - require explicit "selected" or "selection" with congratulations
    (EmailCategory.RESULT_ANNOUNCEMENT,
     ["congratulations !", "congratulations!!", "congratulation!!", "congratulation !",
      "selection list", "selection lists", "selected candidates",
      "result announcement", "results are announced", "approved list",
      "approval list", "shortlisted candidates"],
     Priority.HIGH),
    # Assessment Link - must be interview scheduling, not just "next round"
    (EmailCategory.ASSESSMENT_LINK,
     ["online test", "assessment link", "assessment is scheduled",
      "coding test", "aptitude test", "written test", "technical test",
      "exam is scheduled", "test is scheduled", "assessment scheduled"],
     Priority.HIGH),
    # GD/PI — must come BEFORE Interview Schedule because a GD/PI email mentions "interview"
    (EmailCategory.GD_PI_SCHEDULE,
     ["gd/pi", "gd & pi", "gd and pi",
      "gd/pi schedule", "gd pi schedule", "group discussion", "personal interview"],
     Priority.HIGH),
    # Interview scheduling (broad) — matched after GD/PI to avoid false positives on GD/PI emails
    (EmailCategory.INTERVIEW_SCHEDULE,
     ["interview timings", "interview slot", "next round of selection", "next round schedule",
      "set-1", "set-2", "interview (set", "timings & shortlist"],
     Priority.CRITICAL),
    # Registration - must have application context; last date to apply is still registration
    (EmailCategory.REGISTRATION_LINK,
     ["registration", "register", "application open", "application window",
      "apply for", "submit your application", "register now",
      "can apply using the link", "reg/-", "reg /-", "internship - registration",
      "offer - registration", "dream internship - registration",
      "last date to apply", "last date", "deadline to apply"],
     Priority.HIGH),
    # Eligibility - phrase-level only, since "eligible" alone appears in
    # almost every CDC registration email and would steal those matches.
    (EmailCategory.ELIGIBILITY_CRITERIA,
     ["eligibility criteria", "eligibility is", "eligibil", "meet the criteria",
      "criteria for"],
     Priority.MEDIUM),
    # Company name extraction: "Applied Student" patterns are assessments
    (EmailCategory.ASSESSMENT_LINK,
     ["applied student assessment", "assessment is scheduled", "applied student test"],
     Priority.HIGH),
    # Deadlines
    (EmailCategory.DEADLINE_REMINDER,
     ["deadline", "due date", "last date", "closing date", "extended deadline"],
     Priority.CRITICAL),
    # Company profile — must come BEFORE placement drive so "company profile" isn't
    # stolen by the placement-drive rule. Also keep PLACEMENT_DRIVE separate for
    # pure drive announcements that lack "company profile" phrasing.
    (EmailCategory.COMPANY_PROFILE,
     ["company profile", "profile of the company", "about the company"],
     Priority.LOW),
    # Drive / company info announcements (does not include "company profile" — already handled above)
    (EmailCategory.PLACEMENT_DRIVE,
     ["placement drive", "recruitment drive", "campus recruitment",
      "recruitment at", "internship 2027 batch",
      "dream core internship", "dream internship", "dream internship -",
      "offer - 2027", "internship - 2027",
      "drive announcement", "drive details", "drive opportunity",
      "non - cdc", "non - pat", "opportunity for students"],
     Priority.MEDIUM),
]

# Words that, stripped from the start of a subject, reveal the company name.
_COMPANY_NOISE = re.compile(
    r"\b(re:|update|urgent|immediately|report immediately|kindly|please)\b.*$",
    re.I,
)
_COMPANY_TAIL = re.compile(
    r"\s+[-–—:|]*(\s*(pre-placement|preplacement|dream|super dream|core|online|campus)"
    r"\s*(talk|test|interview|internship|drive|offer|registration|shortlist|selection|batch)"
    r".*)?$",
    re.I,
)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")

_DATE_RE = re.compile(
    r"(\d{1,2}(?:st|nd|rd|th)?\s+(?:january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\s+\d{4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"\.?\w*\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}/\d{1,2}/\d{2,4})",
    re.I,
)
_TIME_RE = re.compile(r"\b(\d{1,2})[:\.‏](\d{2})\s*(am|pm)?\b", re.I)

# Enhanced extraction patterns
_ROLE_PATTERNS = [
    (r"\b(intern|internship|full[-\s]?time\s?developer|fte|f(\w*)?\s?(offer|job)\b)", re.I),
    (r"\b(core|dream|super\s?dream)\s+(intern|internship)\b", re.I),
    (r"\b(sde|software\s?engineer|developer|programmer)\b", re.I),
]

_LOCATION_PATTERNS = [
    (r"\b(on[-\s]?campus|in[-\s]?[-\s]?[a-z]+|[-\s]?india|[a-z]+[-\s]?india)\b", re.I),
    (r"\b(remote|work[-\s]?from[-\s]?home)\b", re.I),
]

_CTC_PATTERN = re.compile(
    r"\b((?:rs|₹|inr|lakhs?|crores?)\s*(?:\.?\d+(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:lakhs?|crores?)?|(?:\d+(?:,\d{3})*(?:\.\d+)?\s*(?:lakhs?|crores?|rs|₹|inr)|inr\s*\d+(?:,\d{3})*(?:\.\d+)?))\b",
    re.I
)

_PHONE_PATTERN = re.compile(r"\b(\+?\d{1,3}[-.\s]?)?\d{10,15}\b")
_EMAIL_PATTERN = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")

# Company name dictionary for common recruiters (to improve extraction)
_COMPANY_KNOWN = [
    "Labcorp", "Wipro", "Tata Motors", "Amazon", "Microsoft", "Google",
    "Meta", "Apple", "NVIDIA", "Intel", "Qualcomm", "Oracle", "IBM",
    "Accenture", "Deloitte", "PwC", "KPMG", "Ernst & Young",
    "Flipkart", "Swiggy", "Zomato", "Paytm", "Ola", "Uber",
    "Fidelity International", "Zerowatt", "Kinaxis", "Ericsson",
    "Honeywell", "Hitachi Energy", "LifeSciences Consultants", "Xeno",
    "Joulestowatts", "Kuttukaran Group", "YANMAR Engine", "DHL",
    "Visteon", "VizExperts", "Johnson Controls", "Collins Aerospace",
    "StatusNeo", "ArcelorMittal", "Systra", "Zen data Shastra",
    "Rathinam Group", "Off campus",
]


def _extract_company(subject: str) -> Optional[str]:
    """Extract company name from subject line with improved heuristics."""
    if not subject:
        return None
    s = subject.strip()

    # Try to match known company names first (more reliable)
    s_lower = s.lower()
    for company in _COMPANY_KNOWN:
        if company.lower() in s_lower:
            return company

    # Fall back to regex extraction
    s = _COMPANY_NOISE.sub("", s) or s
    s = _COMPANY_TAIL.sub("", s).strip()
    s = _YEAR.sub("", s).strip()
    s = s.strip("-–—:| \xa0*")
    if len(s) >= 2:
        return s
    return None


def _extract_role(text: str) -> Optional[str]:
    """Extract role type from email content."""
    if not text:
        return None
    text_lower = text.lower()

    # Check for internship/offer patterns
    if re.search(r"\b(internship|dream internship|super dream internship)\b", text_lower):
        return "intern"
    if re.search(r"\b(offer|ppo|regular offer|core offer)\b", text_lower):
        if re.search(r"\b(full[-\s]?time\s?developer|fte)\b", text_lower):
            return "full-time developer"
        return "offer"
    if re.search(r"\b(software development intern|software engineer intern)\b", text_lower):
        return "software engineer intern"

    # Pattern matching for roles
    for pattern, _ in _ROLE_PATTERNS:
        match = re.search(pattern, text_lower)
        if match:
            return match.group(1).lower().strip()

    return None


def _extract_location(text: str) -> Optional[str]:
    """Extract location information from email."""
    if not text:
        return None
    text_lower = text.lower()

    # Check for remote
    if "remote" in text_lower or "work-from-home" in text_lower:
        return "remote"

    # Check for campus-related
    if "on-campus" in text_lower or "onsite" in text_lower:
        return "onsite"

    # Indian cities/ locations pattern
    location_patterns = [
        "bangalore", "bengaluru", "hyd", "chennai", "mumbai",
        "pune", "delhi", "gurgaon", "noida", "hyderabad",
        "india", "visakhapatnam", "ahmedabad", "kolkata"
    ]

    for loc in location_patterns:
        if loc in text_lower:
            return loc.capitalize() if loc != "hyd" else "Hyderabad"

    return None


def _extract_ctc(text: str) -> Optional[str]:
    """Extract CTC (Cost to Company) information from email."""
    if not text:
        return None

    # Direct salary patterns
    match = _CTC_PATTERN.search(text)
    if match:
        return match.group(0).strip()

    return None


def _extract_contact_info(text: str) -> Dict[str, Optional[str]]:
    """Extract contact information from email body."""
    result = {"email": None, "phone": None}

    # Email
    email_match = _EMAIL_PATTERN.search(text)
    if email_match:
        result["email"] = email_match.group(0)

    # Phone - avoid matching common numbers
    phone_matches = _PHONE_PATTERN.findall(text)
    if phone_matches:
        # Take the first phone number that looks like an Indian number
        for phone in phone_matches:
            phone_clean = re.sub(r"\D", "", phone)
            if len(phone_clean) >= 10:
                result["phone"] = phone_clean
                break

    return result


def _extract_deadline(text: str) -> Optional[str]:
    date = _DATE_RE.search(text)
    time = _TIME_RE.search(text)
    if not date and not time:
        return None
    parts = []
    if date:
        parts.append(date.group(1).strip())
    if time:
        t = f"{time.group(1)}:{time.group(2)}"
        mer = (time.group(3) or "").lower()
        parts.append(t + mer)
    return " ".join(parts)


def classify(subject: str, body_preview: str = "") -> Dict[str, Any]:
    """Classify one email deterministically.

    Returns the same shape the Gemini path produces:
      {classification, priority, extracted_data, confidence, classifier, needs_llm}
    """
    text = f"{subject or ''} {body_preview or ''}".lower()

    for cat, phrases, priority in _RULES:
        if any(p in text for p in phrases):
            raw = f"{subject or ''} {body_preview or ''}"
            # Enhanced extraction
            role = _extract_role(raw)
            location = _extract_location(raw)
            ctc = _extract_ctc(raw)
            contact = _extract_contact_info(raw)

            return {
                "classification": cat.value,
                "priority": priority.value,
                "extracted_data": {
                    "company_name": _extract_company(subject or ""),
                    "role": role,
                    "location": location,
                    "deadline": _extract_deadline(raw),
                    "contact_info": contact,
                    "ctc": ctc,
                    "recruitment_stage": None,  # To be populated later
                },
                "confidence": 0.9,
                "classifier": "keyword",
                "needs_llm": False,
            }

    # No rule matched — genuinely ambiguous for the rule engine.
    return {
        "classification": EmailCategory.OTHER.value,
        "priority": Priority.INFO.value,
        "extracted_data": {
            "company_name": _extract_company(subject or ""),
            "role": _extract_role(f"{subject or ''} {body_preview or ''}"),
            "location": _extract_location(f"{subject or ''} {body_preview or ''}"),
            "deadline": _extract_deadline(f"{subject or ''} {body_preview or ''}"),
            "contact_info": _extract_contact_info(f"{subject or ''} {body_preview or ''}"),
            "ctc": _extract_ctc(f"{subject or ''} {body_preview or ''}"),
            "recruitment_stage": None,
        },
        "confidence": 0.0,
        "classifier": "keyword",
        "needs_llm": True,
    }