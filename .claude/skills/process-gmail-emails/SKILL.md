---
name: process-gmail-emails
description: Run and verify the Gmail Agent email classification pipeline — trigger a batch, check that emails were stored and classified, and diagnose Gemini quota failures. Use when the user asks to process new emails, check the email dashboard, re-run classification, or investigate why emails are all "Other".
---

# Process Gmail Emails

Pipeline: Gmail fetch → dedup → Gemini classification → SQLite → digest.
Driven by the FastAPI backend (`scripts/email_processor.py`), not `scripts/process_emails.py` (that one is standalone/cron-only).

## Prerequisites

- Backend running on `http://localhost:8000`. If not:
  ```bash
  cd /home/Jaswanth25/gmail_agent && source .env && nohup uvicorn backend.main:app --host 0.0.0.0 --port 8000 > server.log 2>&1 &
  ```
- OAuth token valid: `python3 test_oauth.py` (prints "Gmail access verified!"). If it fails, the user must run the OAuth flow themselves (`python3 scripts/gmail_oauth.py`) — classifier blocks token/secret commands.

## Run a batch

```bash
curl -s -X POST -H "X-API-Key: demo-key" \
  "http://localhost:8000/api/process-emails?max_results=50"
```

Success shape:
```json
{"status":"processed","total_fetched":50,"unique_processed":N,"saved":N,"failed":0,"classifications":{...},"priority":{...}}
```

- `unique_processed: 0` is normal on re-runs (dedup by `gmail_message_id`) — not an error.
- `failed > 0` or all classifications landing in `"Other": N` → check Gemini:
  ```bash
  tail -40 logs/email_processor.log
  ```
  - `Gemini 429 ... quota` = free-tier daily limit exhausted (20 req/day on `gemini-3.8-flash`, metric `generate_content_free_tier_requests`). Not code-fixable: wait for the ~24h reset, or set `GEMINI_MODEL` to a model with free quota, or use a paid/billed API key.
  - `Gemini 404 ... model not found` = model unavailable for this account; switch `GEMINI_MODEL` in `.env`.

## Verify results

```bash
curl -s -H "X-API-Key: demo-key" "http://localhost:8000/api/emails?limit=10" | python3 -m json.tool | head -60
```

Check the `classification` field on recent rows: it should be an `EmailCategory` value like `"Placement Drive"`, `"Interview Schedule"`, `"Assessment Link"` — not every row `"Other"`. Also check `extracted_data` (company_name, deadline) is populated for real classification passes.

Optional digest check:
```bash
curl -s -H "X-API-Key: demo-key" "http://localhost:8000/api/digest/preview" | head -40
```

## Security rules (hard)

- Never print or transmit values from `.env` (Gmail OAuth client id/secret, `GEMINI_API_KEY`, `ENCRYPTION_KEY`). Read them only inside commands that consume them.
- Never echo `token.json` or `.enc_key` contents.
- The API key for local dev is `demo-key` — safe to use in curl examples; do not reuse it outside localhost.
