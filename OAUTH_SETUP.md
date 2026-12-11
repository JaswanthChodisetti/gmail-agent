# Gmail & Google OAuth Setup Guide

## Step 1: Create Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click **"Select a project"** → **"New Project"**
3. Name it `gmail-agent` (or your preferred name)
4. Click **Create**

## Step 2: Enable Required APIs

In the Cloud Console:
1. Navigate to **APIs & Services** → **Library**
2. Search and enable these APIs:
   - **Gmail API** (`gmail.googleapis.com`)
   - **Calendar API** (`calendar.googleapis.com`)
   - **Tasks API** (`tasks.googleapis.com`)
   - **Google Drive API** (for PDF parsing from shortlists)

## Step 3: Configure OAuth Consent Screen

1. Go to **APIs & Services** → **OAuth consent screen**
2. Choose **External** user type
3. Fill in:
   - **App name**: `Gmail Agent`
   - **User support email**: Your email
   - **Developer contact email**: Your email
4. Scopes: Add these later if prompted
5. Test users: Add your Gmail addresses
6. Click **Save and Continue** through remaining screens

## Step 4: Create OAuth 2.0 Credentials

1. Go to **APIs & Services** → **Credentials**
2. Click **+ CREATE CREDENTIALS** → **OAuth client ID**
3. Application type: **Desktop app**
4. Name: `Gmail Agent Desktop`
5. Click **Create**
6. Download the JSON file → rename to `credentials.json`

### For Personal Gmail Account

Repeat steps 3–6 but create a second client ID for personal use:
- Name: `Gmail Agent Personal Desktop`
- Save as `personal_credentials.json`

## Step 5: Add Redirect URI

1. In the credentials page, click the created credential
2. Under **Authorized redirect URIs**, add:
   ```
   http://localhost:8000/api/auth/google/callback
   ```
3. Also add personal account callback:
   ```
   urn:ietf:wg:oauth:2.0:oob
   ```

## Step 6: Run OAuth Flow

```bash
cd /path/to/gmail_agent

# College account
source .venv/bin/activate
python scripts/gmail_oauth.py

# Personal account (optional)
python scripts/personal_gmail_oauth.py
```

The script will:
1. Open browser for Google sign-in
2. Show authorization URL → copy/paste into terminal
3. Store encrypted token as `token.json`

## Step 7: Verify Setup

```bash
python test_oauth.py
python test_personal_oauth.py
```

Expected output:
```
✅ Token refreshed successfully
✅ Gmail access verified!
   - User ID: your.email@vitapstudent.ac.in
   - Messages total: NNNN
   - History ID: NNNNN
```

## Common Issues

| Problem | Solution |
|---------|----------|
| "Consent screen not configured" | Complete Step 3 fully, add yourself as test user |
| "Redirect URI mismatch" | Ensure exact URI matches in both code and console |
| "Scopes missing" | Re-authorize after adding scopes to consent screen |
| Token expires quickly | Check `refresh_token` exists in credentials; set longer expiry in `.env` |
| Google says "This app isn't verified" | Add your domain to authorized domains in consent screen settings |

## Security Best Practices

- 🔒 Never commit `credentials.json`, `token.json`, or `.enc_key` to git
- 🔑 Use separate Google Cloud projects for dev vs production
- 🔄 Rotate OAuth tokens annually via re-authentication
- 📝 Keep `credentials.json` secure — it contains your client secret

---

*For Google Calendar / Tasks reminder setup, see [DEPLOY.md](./DEPLOY.md)*
