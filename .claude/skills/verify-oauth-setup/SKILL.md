---
name: verify-oauth-setup
description: Full OAuth verification flow — refreshes the Gmail token, re-stores it encrypted, and verifies live Gmail API access with the user's account details. Use when the user asks to verify OAuth, test the token, or check Gmail access.
---

# Verify OAuth Setup

Runs the complete OAuth test from `scripts/gmail_oauth.py --test`:

1. Loads encrypted token (`token.json` + `.enc_key`)
2. Refreshes if expired (has `refresh_token`)
3. Re-encrypts and stores the refreshed token
4. Calls Gmail API `users.getProfile` to verify access
5. Prints the account email, message count, and history ID

## Prerequisites

- `credentials.json` exists (OAuth client ID/secret from Google Cloud Console)
- `.enc_key` exists (created on first run)
- `token.json` exists (created by previous OAuth flow)
- All three files are in the project root

## Run it

```bash
python3 scripts/gmail_oauth.py --test
```

## Expected success output

```
✅ Token refreshed successfully
✅ Token stored encrypted at: ./token.json
🔑 Encryption key stored at: ./.enc_key
✅ Gmail access verified!
   - User ID: jaswanth.23bce7065@vitapstudent.ac.in
   - Messages total: 10090
   - History ID: 1882075
```

## If it fails

| Symptom | Fix |
|---------|-----|
| `credentials.json` missing | Download OAuth client JSON from Google Cloud Console → save as `credentials.json` |
| `.enc_key` missing | Delete `token.json` and re-run `python3 scripts/gmail_oauth.py` (interactive flow) |
| `token.json` missing / decrypt failed | Re-run `python3 scripts/gmail_oauth.py` (interactive flow) |
| "Token is expired, but has refresh token" in test_oauth.py | This is normal — `--test` handles the refresh. Just run `--test`. |
| Gmail access verification fails | Scopes may be incomplete. Check `SCOPES` in `scripts/gmail_oauth.py` includes `gmail.readonly`, `calendar.events`, `tasks`, `tasks.readonly`. Re-run full flow. |

## Security rules (hard)

- Never print or transmit `credentials.json` contents (client_id/client_secret).
- Never print or transmit `.enc_key` or `token.json` contents.
- The user runs this command themselves — do not run OAuth flows that print secrets.