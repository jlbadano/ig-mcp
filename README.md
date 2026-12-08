[![Verified on MseeP](https://mseep.ai/badge.svg)](https://mseep.ai/app/7bde8131-7019-405f-89d1-cef574a8129a)

[![MSeeP.ai Security Assessment Badge](https://mseep.net/pr/jlbadano-ig-mcp-badge.png)](https://mseep.ai/app/jlbadano-ig-mcp)
# Instagram MCP Server

<!-- mcp-name: io.github.jlbadano/ig-mcp -->

A Model Context Protocol (MCP) server that provides seamless integration with Instagram's Graph API, enabling AI applications to interact with Instagram Business accounts programmatically.

**Quick install:** `npx -y @jlbadano/ig-mcp` (Node wrapper → Python runtime via `uvx`; see [Installation](#installation)).

## Features

### 🔐 Auth modes (hybrid)
- **Facebook Login** (default): Page-linked Instagram Business API on `graph.facebook.com`
- **Instagram Login**: No Facebook Page required; `graph.instagram.com` + `instagram_business_*` scopes  
  Set `INSTAGRAM_AUTH_MODE=instagram_login`. See [AUTHENTICATION_GUIDE.md](AUTHENTICATION_GUIDE.md).

### 🔧 Tools (Model-controlled)
- **Get Profile Info**: Retrieve Instagram business profile details
- **Get Media Posts**: Fetch recent posts from an Instagram account
- **Get Media Insights**: Retrieve engagement metrics for specific posts
- **Publish Media**: Feed photo (or video as Reel shared to feed) with aspect-ratio checks
- **Publish Reel**: Short-form Reel with optional cover / share_to_feed
- **Publish Story**: 24h Story (image or video)
- **Publish Carousel**: Album of 2–10 images/videos
- **Get Container Status**: Poll media container processing (`FINISHED` / `IN_PROGRESS` / …)
- **Get Media Comments** / **Get Comment** / **Get Comment Replies**: Read comments on posts
- **Reply To Comment**: Public reply under a comment
- **Hide Comment**: Hide or unhide a comment (media owner)
- **Delete Comment**: Permanently delete a comment (media owner)
- **Set Media Comments Enabled**: Turn comments on/off for a post
- **Get Account Pages**: List Facebook pages connected to the account (Facebook Login only)
- **Search Hashtag** / **Get Hashtag Recent Media** / **Get Hashtag Top Media**: Public hashtag discovery (Facebook Login + Public Content Access only)
- **Get Content Publishing Limit**: Rolling publish quota usage (`quota_usage` / `quota_total`) — both auth modes
- **Get Stories** / **Get Story Insights**: List live Stories (Facebook Login) and Story metrics while live (~24h)
- **Get Tagged Media**: Media where you were photo-tagged (`/{id}/tags`) — Facebook Login only (not caption @mentions)
- **Business Discovery**: Public profile/media for another Business/Creator via `business_discovery.username(<target>)` — Facebook Login only
- **Get Conversations**: List Instagram DM conversations (requires messaging permission / often Advanced Access)
- **Get Conversation Messages**: Read messages from specific conversations
- **Send DM**: Reply to Instagram direct messages
- **Validate Access Token**: Check token validity and report auth mode
- **Exchange Access Token**: Short-lived → long-lived (FB `fb_exchange_token` / IG `ig_exchange_token`)
- **Refresh Access Token**: Refresh Instagram Login long-lived tokens (`ig_refresh_token`)
- **Debug Access Token**: Inspect scopes / expiry via `debug_token` (or `/me` fallback)

### 📊 Resources (Application-controlled)
- **Profile Data**: Access to profile information including follower counts, bio, etc.
- **Media Feed**: Recent posts with engagement metrics
- **Insights Data**: Detailed analytics for posts and account performance

### 💬 Prompts (User-controlled)
- **Analyze Engagement**: Pre-built prompt for analyzing post performance
- **Content Strategy**: Template for generating content recommendations
- **Hashtag Analysis**: Prompt for hashtag performance evaluation

### 🚚 Transports
- **stdio** (default): Claude Desktop / local MCP clients (`MCP_TRANSPORT=stdio`)
- **Streamable HTTP** (optional): `MCP_TRANSPORT=streamable_http` binds `127.0.0.1:8000/mcp` by default with DNS-rebinding protection. Non-loopback binds require `MCP_HTTP_ALLOW_REMOTE=true` and a reverse proxy with auth — do not expose bare.

## Prerequisites

1. **Instagram professional account** (Business or Creator)
2. **Meta Developer app** (Business type)
3. **Access token** for your chosen auth mode (see below)
4. **Python 3.10+**: For running the MCP server (required by MCP dependencies)

**Facebook Login** additionally needs a Facebook Page linked to Instagram.  
**Instagram Login** does **not** require a Page.

### Required Instagram API Permissions

**Facebook Login** — Standard Access (typical):
- `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`, `instagram_manage_comments`
- `pages_show_list`, `pages_read_engagement`, related Page permissions as needed

**Facebook Login** — App Review features:
- `instagram_manage_messages` — Direct Messaging (often Advanced Access)
- **Instagram Public Content Access** — hashtag search / recent / top media

**Facebook Login** — discovery extras (Page-linked):
- `get_stories`, `get_tagged_media`, `business_discovery` (needs `instagram_basic`, `instagram_manage_insights`, `pages_read_engagement` as applicable)
- Instagram Login cannot list Stories, access photo-tags, or call `business_discovery` (Meta platform limits)

**Instagram Login** scopes:
- `instagram_business_basic`, `instagram_business_content_publish`
- `instagram_business_manage_comments`, `instagram_business_manage_messages`
- Note: hashtag Graph edges, `business_discovery`, Stories list, and photo-tags are **not** available on Instagram Login (Meta platform limit)
- `get_content_publishing_limit` and Story insights (when you already have a Story `media_id`) still work

> ⚠️ **Instagram DM Features**: Messaging often needs Advanced Access for accounts you do not own/manage. See [INSTAGRAM_DM_SETUP.md](INSTAGRAM_DM_SETUP.md).

## 🔑 How to Get Instagram API Credentials

> 📖 **Quick Start**: See [AUTHENTICATION_GUIDE.md](AUTHENTICATION_GUIDE.md) for both auth modes (Facebook Login **and** Instagram Login without a Page).

The walkthrough below is the classic **Facebook Login / Page-linked** path. For **Instagram Login** (no Page), use Path A in the authentication guide instead — do **not** use the deprecated Instagram Basic Display product.

### Step 1: Set Up Instagram Business Account

1. **Convert to Business Account** (if not already):
   - Open Instagram app → Settings → Account → Switch to Professional Account
   - Choose "Business" → Select a category → Complete setup

2. **Connect to Facebook Page** (Facebook Login mode only):
   - Go to Instagram Settings → Account → Linked Accounts → Facebook
   - Connect to an existing Facebook Page or create a new one
   - **Important**: The Facebook Page must be owned by you
   - Skip this if you use `INSTAGRAM_AUTH_MODE=instagram_login`

### Step 2: Create Meta / Facebook App

1. **Go to Facebook Developers**:
   - Visit [developers.facebook.com](https://developers.facebook.com)
   - Log in with your Facebook account

2. **Create New App**:
   - Click "Create App" → Choose "Business" → Click "Next"
   - Fill in app details:
     - **App Name**: Choose a descriptive name (e.g., "My Instagram MCP Server")
     - **App Contact Email**: Your email address
   - Click "Create App"

3. **Add Instagram Graph API** (Facebook Login path):
   - In your app dashboard, click "Add Product"
   - Find **Instagram Graph API** → Click "Set Up"
   - Do **not** rely on the legacy Instagram Basic Display product

4. **Instagram Login path (alternative)**:
   - Use **Instagram → API setup with Instagram business login** on a Business-type app
   - Details: [AUTHENTICATION_GUIDE.md](AUTHENTICATION_GUIDE.md) Path A

### Step 3: Get App Credentials

1. **Get App ID and Secret**:
   - In your Facebook app dashboard, go to Settings → Basic
   - Copy your **App ID** and **App Secret**
   - **Important**: Keep the App Secret secure and never share it publicly

### Step 4: Set Up Instagram Business API Access

1. **Add Instagram Graph API Product**:
   - In your app dashboard, click "Add Product"
   - Find "Instagram Graph API" → Click "Set Up"

2. **Configure Permissions**:
   - Go to Instagram Graph API → Permissions
   - Request the following permissions:
     - `instagram_basic`
     - `instagram_content_publish`
     - `instagram_manage_insights`
     - `pages_show_list`
     - `pages_read_engagement`

### Step 5: Generate Access Token

#### Option A: Using Facebook Graph API Explorer (Recommended for Testing)

1. **Go to Graph API Explorer**:
   - Visit [developers.facebook.com/tools/explorer](https://developers.facebook.com/tools/explorer)

2. **Configure Explorer**:
   - Select your app from the dropdown
   - Click "Generate Access Token"
   - Select required permissions when prompted

3. **Get Page Access Token**:
   - In the explorer, make a GET request to: `/me/accounts`
   - Find your Facebook Page in the response
   - Copy the `access_token` for your page

4. **Get Instagram Business Account ID**:
   - Use the page access token to make a GET request to: `/{page-id}?fields=instagram_business_account`
   - Copy the Instagram Business Account ID from the response

#### Option B: Using Facebook Login Flow (Recommended for Production)

1. **Set Up Facebook Login**:
   - In your app dashboard, add "Facebook Login" product
   - Configure Valid OAuth Redirect URIs

2. **Implement OAuth Flow**:
   ```python
   # Example OAuth URL
   oauth_url = f"https://www.facebook.com/v19.0/dialog/oauth?client_id={app_id}&redirect_uri={redirect_uri}&scope=pages_show_list,instagram_basic,instagram_content_publish,instagram_manage_insights"
   ```

3. **Exchange Code for Token**:
   ```python
   # Exchange authorization code for access token
   token_url = f"https://graph.facebook.com/v19.0/oauth/access_token?client_id={app_id}&redirect_uri={redirect_uri}&client_secret={app_secret}&code={auth_code}"
   ```

### Step 6: Get Long-Lived Access Token

Short-lived tokens expire in 1 hour. Convert to long-lived token (60 days):

```bash
curl -X GET "https://graph.facebook.com/v19.0/oauth/access_token?grant_type=fb_exchange_token&client_id={app_id}&client_secret={app_secret}&fb_exchange_token={short_lived_token}"
```

### Step 7: Set Up Environment Variables

Create a `.env` file in your project root:

```env
# Auth mode: facebook_login (default) or instagram_login
INSTAGRAM_AUTH_MODE=facebook_login

# Facebook App Credentials (required for facebook_login)
FACEBOOK_APP_ID=your_app_id_here
FACEBOOK_APP_SECRET=your_app_secret_here

# Instagram Access Token (long-lived)
INSTAGRAM_ACCESS_TOKEN=your_long_lived_access_token_here

# Facebook Login: Page-linked Instagram Business Account ID
INSTAGRAM_BUSINESS_ACCOUNT_ID=your_instagram_business_account_id_here

# Instagram Login alternative (no Page):
# INSTAGRAM_AUTH_MODE=instagram_login
# INSTAGRAM_USER_ID=your_ig_user_id_from_me_endpoint

# Optional: API Configuration
INSTAGRAM_API_VERSION=v19.0
RATE_LIMIT_REQUESTS_PER_HOUR=200
CACHE_ENABLED=true
LOG_LEVEL=INFO

# Optional: MCP transport (default stdio)
# MCP_TRANSPORT=streamable_http
# MCP_HTTP_HOST=127.0.0.1
# MCP_HTTP_PORT=8000
# MCP_HTTP_PATH=/mcp
```

### Step 8: Test Your Setup

Run the validation script to test your credentials:

```bash
python scripts/setup.py
```

Or test manually:

```python
import os
import requests

# Test access token
access_token = os.getenv('INSTAGRAM_ACCESS_TOKEN')
response = requests.get(f'https://graph.facebook.com/v19.0/me?access_token={access_token}')
print(response.json())
```

### 🚨 Important Security Notes

1. **Never commit credentials to version control**
2. **Use environment variables or secure secret management**
3. **Regularly rotate access tokens**
4. **Monitor token expiration dates**
5. **Use HTTPS only in production**
6. **Implement proper error handling for expired tokens**

### 🔄 Token Refresh Strategy

Long-lived tokens expire after ~60 days. Prefer the MCP tools:

- `validate_access_token` / `debug_access_token` — check validity (and scopes/expiry when app id+secret are set)
- `exchange_access_token` — short-lived → long-lived (both auth modes; needs app secret)
- `refresh_access_token` — Instagram Login only (`ig_refresh_token`; token must be ≥24h old)

Tools can apply the new token **in memory** for the running process; persist `INSTAGRAM_ACCESS_TOKEN` yourself (`.env` / secret store).

Facebook Login curl fallback:

```bash
curl -X GET "https://graph.facebook.com/v19.0/oauth/access_token?grant_type=fb_exchange_token&client_id={app_id}&client_secret={app_secret}&fb_exchange_token={short_lived_token}"
```

### 📋 Troubleshooting Common Issues

**Error: "Invalid OAuth access token"**
- Check if token has expired; try `exchange_access_token` / `refresh_access_token`
- Verify token has required permissions (`debug_access_token`)
- Facebook Login: ensure Instagram is linked to a Page when using that mode

**Error: "Instagram account not found"**
- Facebook Login: verify `INSTAGRAM_BUSINESS_ACCOUNT_ID` and Page link
- Instagram Login: verify `INSTAGRAM_USER_ID` from `/me?fields=user_id` (or let ig-mcp auto-resolve)
- Ensure account is Business/Creator, not Personal

**Error: "Insufficient permissions"**
- Review required permissions in Facebook App
- Re-generate access token with correct scopes
- Check if app is in Development vs Live mode

**Rate Limiting Issues**
- Implement exponential backoff
- Cache responses when possible
- Monitor rate limit headers in API responses

## Installation

### Recommended: `npx` (no TypeScript rewrite)

The published npm package `@jlbadano/ig-mcp` is a **thin Node launcher**. It bootstraps [Astral uv](https://docs.astral.sh/uv/) if needed, then runs this repo’s **Python** MCP server with `uvx` (stdio by default; Streamable HTTP still via `MCP_TRANSPORT`).

```bash
npx -y @jlbadano/ig-mcp
```

Requires **Node.js 18+**. First run may install `uv` and resolve Python deps; later launches reuse the `uvx` cache.

#### Cursor

Add to Cursor MCP settings (or `.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "instagram": {
      "command": "npx",
      "args": ["-y", "@jlbadano/ig-mcp"],
      "env": {
        "INSTAGRAM_AUTH_MODE": "facebook_login",
        "INSTAGRAM_ACCESS_TOKEN": "your_access_token",
        "FACEBOOK_APP_ID": "your_app_id",
        "FACEBOOK_APP_SECRET": "your_app_secret",
        "INSTAGRAM_BUSINESS_ACCOUNT_ID": "your_ig_business_account_id"
      }
    }
  }
}
```

#### Claude Desktop

Edit `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`; Windows: `%APPDATA%\Claude\`):

```json
{
  "mcpServers": {
    "instagram": {
      "command": "npx",
      "args": ["-y", "@jlbadano/ig-mcp"],
      "env": {
        "INSTAGRAM_AUTH_MODE": "facebook_login",
        "INSTAGRAM_ACCESS_TOKEN": "your_access_token",
        "FACEBOOK_APP_ID": "your_app_id",
        "FACEBOOK_APP_SECRET": "your_app_secret",
        "INSTAGRAM_BUSINESS_ACCOUNT_ID": "your_ig_business_account_id"
      }
    }
  }
}
```

#### Claude Code

```bash
claude mcp add instagram -- npx -y @jlbadano/ig-mcp
```

Then set the Instagram/Facebook env vars in the MCP server env (or shell) as below. A Claude Code plugin stub lives under [`.claude-plugin/`](.claude-plugin/) pointing at the same `npx` command.

Instagram Login (no Page) — same command, different env:

```json
"env": {
  "INSTAGRAM_AUTH_MODE": "instagram_login",
  "INSTAGRAM_ACCESS_TOKEN": "your_access_token",
  "FACEBOOK_APP_ID": "your_app_id",
  "FACEBOOK_APP_SECRET": "your_app_secret",
  "INSTAGRAM_USER_ID": "your_ig_user_id"
}
```

### From source (Python)

1. **Clone the repository**:
```bash
git clone https://github.com/jlbadano/ig-mcp.git
cd ig-mcp
```

2. **Install dependencies**:
```bash
pip install -r requirements.txt
# or: pip install -e .
# or: uvx --from . ig-mcp
```

3. **Set up environment variables**:
```bash
cp env.example .env
# Edit .env with your Instagram API credentials
```

## Configuration

### Environment Variables (.env)

Copy [`env.example`](env.example) for the full list. Minimum:

```env
INSTAGRAM_AUTH_MODE=facebook_login
INSTAGRAM_ACCESS_TOKEN=your_long_lived_access_token
FACEBOOK_APP_ID=your_facebook_app_id
FACEBOOK_APP_SECRET=your_facebook_app_secret
INSTAGRAM_BUSINESS_ACCOUNT_ID=your_instagram_business_account_id
# Instagram Login alternative:
# INSTAGRAM_AUTH_MODE=instagram_login
# INSTAGRAM_USER_ID=your_ig_user_id
# Optional HTTP: MCP_TRANSPORT=streamable_http
```

### MCP Client Configuration

Prefer the **`npx`** snippets above. For a checked-in example (npx + python fallback notes), see [`config/mcp_client_config.json`](config/mcp_client_config.json).

Local Python (dev) alternative:

```json
{
  "mcpServers": {
    "instagram": {
      "command": "python",
      "args": ["-m", "src.instagram_mcp_server"],
      "cwd": "/path/to/ig-mcp",
      "env": {
        "INSTAGRAM_AUTH_MODE": "facebook_login",
        "INSTAGRAM_ACCESS_TOKEN": "your_access_token",
        "FACEBOOK_APP_ID": "your_app_id",
        "FACEBOOK_APP_SECRET": "your_app_secret",
        "INSTAGRAM_BUSINESS_ACCOUNT_ID": "your_ig_business_account_id"
      }
    }
  }
}
```

## Usage Examples

### Using with Claude Desktop

1. **Get Profile Information**:
```
Can you get my Instagram profile information?
```

2. **Analyze Recent Posts**:
```
Show me my last 5 Instagram posts and their engagement metrics
```

3. **Publish Content**:
```
Upload this image to my Instagram account with the caption "Beautiful sunset! #photography #nature"
```

### Using with Python MCP Client

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Connect to the Instagram MCP server
server_params = StdioServerParameters(
    command="python",
    args=["src/instagram_mcp_server.py"]
)

async with stdio_client(server_params) as (read, write):
    async with ClientSession(read, write) as session:
        await session.initialize()
        
        # Get profile information
        result = await session.call_tool("get_profile_info", {})
        print(result)
```

## API Endpoints Covered

### Profile Management
- Get business profile information
- Update profile details (future feature)

### Media Management
- Retrieve recent posts
- Get specific media details
- Upload and publish new content
- Delete media (future feature)

### Analytics & Insights
- Post engagement metrics (likes, comments, shares)
- Account insights (reach, impressions)
- Hashtag performance analysis

### Account Management
- List connected Facebook pages
- Switch between business accounts

## Rate Limiting & Best Practices

The server implements intelligent rate limiting to comply with Instagram's API limits:

- **Profile requests**: 200 calls per hour
- **Media requests**: 200 calls per hour  
- **Publishing**: 25 posts per day
- **Insights**: 200 calls per hour

### Best Practices
1. Cache frequently accessed data
2. Use batch requests when possible
3. Implement exponential backoff for retries
4. Monitor rate limit headers

## Error Handling

The server provides comprehensive error handling for common scenarios:

- **Authentication errors**: Invalid or expired tokens
- **Permission errors**: Missing required permissions
- **Rate limiting**: Automatic retry with backoff
- **Network errors**: Connection timeouts and retries
- **API errors**: Instagram-specific error responses

## Security Considerations

1. **Token Security**: Store access tokens securely
2. **Environment Variables**: Never commit tokens to version control
3. **HTTPS Only**: All API calls use HTTPS
4. **Token Refresh**: Implement automatic token refresh
5. **Audit Logging**: Log all API interactions

## Development

### Project Structure
```
ig-mcp/
├── bin/ig-mcp.js                  # npm/npx → uvx Python launcher
├── package.json                   # @jlbadano/ig-mcp (npm)
├── server.json                    # MCP registry metadata
├── src/
│   ├── instagram_mcp_server.py    # Main MCP server
│   ├── instagram_client.py        # Instagram API client
│   └── models/                    # Data models
├── tests/                         # Unit and integration tests
├── config/                        # Configuration files
├── setup.py                       # PyPI package name: ig-mcp
├── requirements.txt               # Python dependencies
├── env.example                    # Environment variables template
└── README.md                      # This file
```

### Publishing (`npx` / PyPI)

Maintainers (do **not** publish from CI unless intentionally wired):

1. Bump **the same** `version` in `package.json` and `setup.py` (and `server.json` / `.claude-plugin/plugin.json` when cutting a release).
2. **npm** (scoped public package):
   ```bash
   npm login   # or NPM_TOKEN
   npm publish --access public
   ```
   Package: `@jlbadano/ig-mcp` — users run `npx -y @jlbadano/ig-mcp`.
3. **PyPI** (optional but recommended for `uvx ig-mcp==x.y.z` without the npm-bundled sources):
   ```bash
   python -m pip install build twine
   python -m build
   twine upload dist/*
   ```
   Package name is **`ig-mcp`** (the old name `instagram-mcp-server` on PyPI is a different project).
4. Optional MCP Registry: after npm is live, publish `server.json` with [mcp-publisher](https://github.com/modelcontextprotocol/registry) (`mcpName` in `package.json` must stay `io.github.jlbadano/ig-mcp`).

Override the Python source the wrapper launches with `IG_MCP_PYTHON_PACKAGE` (local path, `git+https://…`, or a PyPI spec such as `ig-mcp==1.0.0`).

### Running Tests
```bash
# Run all tests
python -m pytest tests/

# Run with coverage
python -m pytest tests/ --cov=src/

# Run specific test file
python -m pytest tests/test_instagram_client.py
```

### Contributing

Please read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, pull request guidelines, and scope. Participation is covered by our [Code of Conduct](CODE_OF_CONDUCT.md). Security reports: [SECURITY.md](SECURITY.md).

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## Troubleshooting

### Common Issues

1. **"Invalid Access Token"**
   - Verify token is not expired
   - Check token permissions
   - Regenerate long-lived token

2. **"Rate Limit Exceeded"**
   - Wait for rate limit reset
   - Implement request queuing
   - Use batch requests

3. **"Permission Denied"**
   - Verify Instagram Business account setup
   - Check Facebook page connection
   - Review API permissions

### Debug Mode
Enable debug logging by setting:
```env
LOG_LEVEL=DEBUG
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Support

- 📧 Email: support@example.com
- 🐛 Issues: [GitHub Issues](https://github.com/jlbadano/ig-mcp/issues)
- 📖 Documentation: [Wiki](https://github.com/jlbadano/ig-mcp/wiki)

## Acknowledgments

- [Model Context Protocol](https://modelcontextprotocol.io/) by Anthropic
- [Instagram Graph API](https://developers.facebook.com/docs/instagram-api/) by Meta
- [FastMCP](https://github.com/jlowin/fastmcp) for rapid MCP development 
