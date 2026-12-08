# Instagram API Authentication - Quick Reference Guide

ig-mcp supports **two official Meta auth modes**. Pick one Meta app configuration — Meta does **not** allow Facebook Login and Instagram Login on the same app.

| Mode | Env | Host | Facebook Page | Best for |
| --- | --- | --- | --- | --- |
| **Facebook Login** (default) | `INSTAGRAM_AUTH_MODE=facebook_login` | `graph.facebook.com` | Required | Page-linked setups; hashtags (Public Content Access); Page discovery |
| **Instagram Login** | `INSTAGRAM_AUTH_MODE=instagram_login` | `graph.instagram.com` | **Not** required | Creators/Businesses without a Page ([issue #32](https://github.com/jlbadano/ig-mcp/issues/32)) |

Both require an Instagram **professional** account (Business or Creator). Personal accounts are not supported. Scraping / unofficial APIs are out of scope.

---

## Path A — Instagram Login (no Page) ✨

Official docs: [Get started](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started) · [Business Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login)

### Prerequisites
- [ ] Instagram Business or Creator account
- [ ] Meta Developer account + **Business** type app
- [ ] App product: **Instagram → API setup with Instagram business login**

### Steps
1. Create a Business Meta app at [developers.facebook.com](https://developers.facebook.com).
2. Open **Instagram → API setup with Instagram business login**.
3. Under **Generate access tokens**, add your Instagram account and copy the **long-lived (~60 day)** token → `INSTAGRAM_ACCESS_TOKEN`.
4. Resolve your user id:
   ```bash
   curl "https://graph.instagram.com/v19.0/me?fields=user_id,username&access_token=YOUR_TOKEN"
   ```
   Use `user_id` as `INSTAGRAM_USER_ID` (optional — ig-mcp can auto-resolve via `/me`).
5. Configure permissions in the Instagram product settings:
   - `instagram_business_basic`
   - `instagram_business_content_publish`
   - `instagram_business_manage_comments` (comment moderation tools)
   - `instagram_business_manage_messages` (DMs)

### `.env` for Instagram Login

```env
INSTAGRAM_AUTH_MODE=instagram_login
INSTAGRAM_ACCESS_TOKEN=your_long_lived_token
INSTAGRAM_USER_ID=your_ig_user_id
# Required for exchange_access_token / debug_access_token:
FACEBOOK_APP_ID=your_meta_app_id
FACEBOOK_APP_SECRET=your_meta_app_secret
```

### Feature notes (Instagram Login)
- ✅ Profile, media, publish (feed/reel/story/carousel), insights, comment moderation, DMs (with messaging permission)
- ✅ `get_content_publishing_limit` and `get_story_insights` (when you already have a Story media ID from `publish_story`)
- ✅ Token tools: `exchange_access_token`, `refresh_access_token`, `debug_access_token`
- ❌ Facebook Page discovery (`get_account_pages`)
- ❌ Hashtag search / recent / top media (use `facebook_login` + Public Content Access)
- ❌ `get_stories`, `get_tagged_media`, `business_discovery` (Meta: Instagram Login cannot access tagging / business discovery / Stories list)
- ❌ Product tagging / partnership ads (Meta platform limits)
- Messaging host is `graph.instagram.com` (`me/conversations`, `/{ig-user-id}/messages`)

### Feature notes (Facebook Login)
- ✅ Everything Instagram Login has, plus `get_account_pages`
- ✅ Hashtag tools when Public Content Access is approved: `search_hashtag`, `get_hashtag_recent_media`, `get_hashtag_top_media`
- ✅ Discovery: `get_stories`, `get_story_insights`, `get_tagged_media` (photo-tags), `business_discovery.username(<target>)`
- ✅ Token tools: `exchange_access_token`, `debug_access_token` (`refresh_access_token` is Instagram Login–only)

### Refresh long-lived Instagram Login tokens

Prefer the MCP tool `refresh_access_token` (applies in-memory; persist the returned token). Curl equivalent:

```bash
curl "https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=LONG_LIVED_TOKEN"
```

(Token must be at least 24h old and still valid.)
---

## Path B — Facebook Login (Page-linked)

### Prerequisites Checklist
- [ ] Instagram Business Account (not Personal)
- [ ] Facebook Page connected to Instagram
- [ ] Facebook Developer Account

### Step-by-Step Setup

#### 1. Create Facebook App (2 minutes)
1. Go to [developers.facebook.com](https://developers.facebook.com)
2. Click **"Create App"** → **"Business"** → **"Next"**
3. Enter app name: `"My Instagram MCP Server"`
4. Enter your email address
5. Click **"Create App"**

#### 2. Add Instagram Graph API (1 minute)
1. In app dashboard, click **"Add Product"**
2. Find **"Instagram Graph API"** → Click **"Set Up"**
3. Do **not** rely on the legacy Instagram Basic Display product

#### 3. Get Your Credentials (1 minute)
1. Go to **Settings** → **Basic**
2. Copy **App ID** and **App Secret**
3. Keep App Secret secure! 🔒

#### 4. Generate Access Token (1 minute)
1. Go to [Graph API Explorer](https://developers.facebook.com/tools/explorer)
2. Select your app from dropdown
3. Click **"Generate Access Token"**
4. Select permissions:
   - `pages_show_list`
   - `pages_read_engagement`
   - `instagram_basic`
   - `instagram_content_publish`
   - `instagram_manage_insights`
   - `instagram_manage_comments`
5. Copy the generated token
6. For hashtag search / recent / top media, request App Review feature **Instagram Public Content Access**

#### 5. Get Instagram Business Account ID (30 seconds)
1. In Graph API Explorer, make GET request to: `/me/accounts`
2. Find your Facebook Page in response
3. Copy the `access_token` for your page
4. Make GET request to: `/{page-id}?fields=instagram_business_account`
5. Copy the Instagram Business Account ID

### `.env` for Facebook Login

```env
INSTAGRAM_AUTH_MODE=facebook_login
FACEBOOK_APP_ID=your_app_id_here
FACEBOOK_APP_SECRET=your_app_secret_here
INSTAGRAM_ACCESS_TOKEN=your_access_token_here
INSTAGRAM_BUSINESS_ACCOUNT_ID=your_instagram_account_id_here

INSTAGRAM_API_VERSION=v19.0
RATE_LIMIT_REQUESTS_PER_HOUR=200
CACHE_ENABLED=true
LOG_LEVEL=INFO
```

---

## ✅ Test Your Setup

```bash
python scripts/setup.py
```

Or call the MCP tool `validate_access_token` — it returns `auth_mode` and validity.

Manual Instagram Login check:

```bash
curl "https://graph.instagram.com/v19.0/me?fields=user_id,username&access_token=YOUR_TOKEN"
```

Manual Facebook Login check:

```bash
curl "https://graph.facebook.com/v19.0/me?fields=id&access_token=YOUR_TOKEN"
```

---

## 🚨 Common Issues & Solutions

### Issue: "Invalid OAuth access token"
Use MCP tools when possible:
- `exchange_access_token` — short → long-lived (both modes; needs app secret)
- `refresh_access_token` — Instagram Login only (`ig_refresh_token`)
- `debug_access_token` — inspect validity / scopes / expiry

**Facebook Login curl:**
```bash
curl "https://graph.facebook.com/v19.0/oauth/access_token?grant_type=fb_exchange_token&client_id=YOUR_APP_ID&client_secret=YOUR_APP_SECRET&fb_exchange_token=YOUR_SHORT_TOKEN"
```
**Instagram Login:** regenerate from App Dashboard, `exchange_access_token`, or `refresh_access_token`.

### Issue: "Instagram account not found"
- Ensure the account is Business/Creator (not Personal)
- Facebook Login: verify Page link and `INSTAGRAM_BUSINESS_ACCOUNT_ID`
- Instagram Login: verify `INSTAGRAM_USER_ID` from `/me?fields=user_id`

### Issue: "get_account_pages requires facebook_login"
You are in Instagram Login mode. Page discovery is intentionally unavailable — use `get_profile_info`.

### Issue: Hashtag tools require facebook_login
Meta only exposes `ig_hashtag_search` / `recent_media` / `top_media` on Facebook Login. Switch `INSTAGRAM_AUTH_MODE=facebook_login`, ensure Instagram Public Content Access App Review, and call `search_hashtag` then recent/top media tools. Own-caption analysis still works via the `hashtag_analysis` prompt in either mode.

### Issue: Discovery tools require facebook_login
`get_stories`, `get_tagged_media`, and `business_discovery` need Facebook Login. Instagram Login can still use `get_content_publishing_limit` and `get_story_insights` when you already have a Story `media_id` (e.g. from `publish_story`). `get_tagged_media` is photo-tags (`/{id}/tags`), not caption @mentions. `business_discovery` only returns other Business/Creator accounts and uses `business_discovery.username(<target>){...}` on your IG User.

### Issue: Insufficient messaging permissions
See [INSTAGRAM_DM_SETUP.md](INSTAGRAM_DM_SETUP.md). Advanced Access often required for accounts you do not own.

---

## 📋 Permissions

### Facebook Login
| Permission | Purpose |
|------------|---------|
| `instagram_basic` | Read basic profile info, media |
| `instagram_content_publish` | Upload and publish content |
| `instagram_manage_insights` | Access analytics and insights |
| `instagram_manage_comments` | Comment moderation (list/reply/hide/delete) |
| `pages_show_list` | List connected Facebook pages |
| `pages_read_engagement` | Often required with comment tools |
| `instagram_manage_messages` | DMs (often Advanced Access) |
| Instagram Public Content Access | Hashtag search / recent / top media (App Review feature) |
| `instagram_manage_insights` | Also required for `business_discovery` and Story/media insights |

### Instagram Login
| Permission | Purpose |
|------------|---------|
| `instagram_business_basic` | Profile + media |
| `instagram_business_content_publish` | Publishing |
| `instagram_business_manage_comments` | Comment moderation |
| `instagram_business_manage_messages` | DMs |

---

## 🔗 Useful Links

- [Instagram Platform overview](https://developers.facebook.com/documentation/instagram-platform/overview)
- [Instagram Login get started](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started)
- [Facebook Login Instagram API](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login)
- [Access Token Debugger](https://developers.facebook.com/tools/debug/accesstoken)

## 🚚 MCP transports

- Default: `MCP_TRANSPORT=stdio` (Claude Desktop / local agents)
- Optional: `MCP_TRANSPORT=streamable_http` → `http://127.0.0.1:8000/mcp` by default
- Non-loopback binds need `MCP_HTTP_ALLOW_REMOTE=true` and a reverse proxy with auth

See `env.example` and the Transports section in [README.md](README.md).

## 🆘 Need Help?

1. Check the [troubleshooting section](README.md#troubleshooting) in README
2. Run `validate_access_token` and confirm `auth_mode`
3. Review Instagram API [error codes](https://developers.facebook.com/docs/instagram-api/reference/error-codes)
4. Run the setup script: `python scripts/setup.py`
