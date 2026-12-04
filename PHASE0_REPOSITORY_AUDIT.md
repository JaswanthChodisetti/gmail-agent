# Phase 0: Repository Audit

## Executive Summary

The Gmail Placement Agent repository is in **excellent shape** for the upgrade transformation. All 50 emails were successfully classified and stored in SQLite. The codebase has a solid foundation with FastAPI backend, deterministic keyword classifier, and structured database models.

## Current Architecture Status

### ✅ Working Components

| Component | Status | Details |
|-----------|--------|---------|
| FastAPI Backend | ✅ Working | 14 API endpoints, CORS, health checks |
| Email Classifier | ✅ Working | Deterministic keyword-based, 0 Gemini API calls |
| Database | ✅ Schema Ready | SQLAlchemy models with relationships defined |
| OAuth Infrastructure | ✅ Configured | token.json, .enc_key present, credentials loaded |
| Gemini Integration | ✅ Code Ready | But not used by default |

### 📊 Classification Results (50 emails)

| Category | Count | Priority |
|----------|-------|----------|
| Result Announcement | 12 | HIGH |
| Placement Drive | 7 | MEDIUM |
| Offer Letter | 7 | CRITICAL |
| Pre-Placement Talk | 6 | HIGH |
| Assessment Link | 5 | HIGH |
| Interview Schedule | 5 | CRITICAL |
| Registration Link | 5 | HIGH |
| Other | 3 | INFO |

### 🔧 Technical Debt / Observations

1. **Gemini 429 Handling**: Fixed to properly distinguish per-minute vs daily quota
2. **Pacing Logic**: Fixed to be conditional only when using Gemini backend
3. **Keyword Specificity**: "eligible" and "registration" terms raised for specificity

## Phase 1 Readiness Assessment

### Files Requiring Enhancement

| File | Purpose | Enhancement Needed |
|------|---------|-------------------|
| `scripts/keyword_classifier.py` | Classification | Add structured extraction (company, role, CTC, location, deadlines) |
| `backend/database.py` | Database | Add recruitment stage tracking, application status |
| `backend/gmail_service.py` | Gmail API | Add shortlist attachment parsing (XLSX, XLS, CSV, PDF) |
| `backend/google_notification_service.py` | Notifications | Already implemented - review needed |
| `shared/models.py` | Enums | Add recruitment stage enum, application status enum |

### Dependencies Already Available

- **pandas**: For CSV/XLSX processing
- **openpyxl**: For XLSX processing  
- **sklearn**: For ML classification (if needed)
- **pdfplumber**: For PDF attachment parsing
- **regex**: For date/company extraction
- **cryptography**: For token encryption

## Upgrade Path - 15 Phases

### Phase 1: Classification Improvement & Evaluation
- Produce ground-truth evaluation table
- Compute confusion matrix (precision/recall/F1 per category)
- Adjust keyword rules based on feedback

### Phase 2: Structured Data Extraction
- Extract company names from all categories
- Extract roles (intern/offer)
- Extract CTC (currency/amount recognition)
- Extract locations
- Extract explicit deadlines

### Phase 3: Student Profile System
- Create `StudentProfile` table
- Store graduation year, batch, skills
- Track eligibility by company requirements

### Phase 4: Opportunity Management
- Create `Opportunity` model
- Link emails to specific opportunities
- Track application status lifecycle

### Phase 5: Deadline Intelligence
- Create `RecruitmentStage` enum
- Add stage tracking to opportunities
- Auto-calculate deadlines based on stage

### Phase 6: Shortlist Detection
- Parse XLLX/XLS/CSV attachments
- Check for candidate lists
- Mark emails as "shortlisted"

### Phase 7: Recruitment Tracking
- Track applications through lifecycle
- ANNOUNCED → REGISTRATION_OPEN → PPT_SCHEDULED → ASSESSMENT_SCHEDULED → SHORTLIST_RELEASED → INTERVIEW_SCHEDULED → RESULT_ANNOUNCED → OFFER_RECEIVED → JOINING_PENDING

### Phase 8: Personal Gmail Integration
- Separate processing for college vs personal Gmail
- Filter by domain (vIT student email)

### Phase 9: Calendar/Tasks Integration
- Review Google Calendar service
- Review Google Tasks service
- Set advance reminders

### Phase 10: Frontend Update
- Update React pages for new data model
- Add opportunity lifecycle views

### Phase 11: Notifications
- Review notification service
- Add WhatsApp integration via Twilio

### Phase 12: Security Hardening
- Review .env handling
- Verify token encryption
- Add rate limiting

### Phase 13: Testing
- Integration tests for new endpoints
- Classification accuracy tests
- Attachment parsing tests

### Phase 14: Documentation
- Update API documentation
- User guide for placement tracking

### Phase 15: Deployment
- CI/CD pipeline review
- Production deployment checklist

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Attachment size limits | Process in batches, warn on large files |
| Rate limiting (Gmail/Google APIs) | Implement exponential backoff |
| False positives in classification | Human review for ambiguous emails |
| Missing deadlines | Fallback to registration date ± 14 days |

## Next Steps

1. ✅ Complete Phase 0 audit (this document)
2. Proceed to Phase 1: Create ground-truth evaluation table
3. Compute precision/recall/F1 metrics
4. Present findings for keyword rule adjustments