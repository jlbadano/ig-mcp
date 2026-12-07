"""
Instagram API client for MCP server.
"""

import json
import re
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import httpx
import structlog
from asyncio_throttle import Throttler
from PIL import Image

from .config import InstagramAuthMode, get_settings
from .models.instagram_models import (
    AccountInsight,
    FacebookPage,
    InsightMetric,
    InsightPeriod,
    InstagramConversation,
    InstagramMedia,
    InstagramMessage,
    InstagramProfile,
    MediaInsight,
    PublishMediaRequest,
    PublishMediaResponse,
    RateLimitInfo,
    SendDMRequest,
    SendDMResponse,
)

logger = structlog.get_logger(__name__)

# Matches the Graph API error #100 that lists the metrics valid for a media
# object, e.g. "(#100) metric[5] must be one of the following values: reach, views, ..."
_VALID_METRICS_RE = re.compile(
    r"must be one of the following values:\s*([a-z0-9_,\s]+)", re.IGNORECASE
)
# Matches the Graph API error #100 raised when known metrics are not available
# for the media type, e.g. "(#100) The Media Insights API does not support the
# ig_reels_avg_watch_time, reels_skip_rate metric for this media product type."
# The API lists every unsupported metric comma-separated but keeps "metric"
# in the singular.
_UNSUPPORTED_METRIC_RE = re.compile(
    r"does not support the ([a-z0-9_]+(?:,\s*[a-z0-9_]+)*) metrics? "
    r"for this media product type",
    re.IGNORECASE,
)


class InstagramAPIError(Exception):
    """Custom exception for Instagram API errors."""

    def __init__(
        self,
        message: str,
        error_code: Optional[int] = None,
        error_subcode: Optional[int] = None,
    ):
        self.message = message
        self.error_code = error_code
        self.error_subcode = error_subcode
        super().__init__(self.message)


class RateLimitExceeded(InstagramAPIError):
    """Exception raised when rate limit is exceeded."""

    pass


class InstagramClient:
    """Instagram Graph API client with rate limiting and error handling."""

    def __init__(self):
        self.settings = get_settings()
        self.base_url = self.settings.instagram_api_url
        self.access_token = self.settings.instagram_access_token

        # Rate limiting
        self.throttler = Throttler(
            rate_limit=self.settings.rate_limit_requests_per_hour, period=3600  # 1 hour
        )

        # HTTP client with timeout and retry configuration
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0),
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )

        # Cache for storing responses
        self._cache: Dict[str, Dict[str, Any]] = {}

        logger.info(
            "Instagram client initialized",
            api_version=self.settings.instagram_api_version,
            auth_mode=self.settings.instagram_auth_mode.value,
            api_base_url=self.settings.instagram_api_base_url,
        )

    async def __aenter__(self):
        """Async context manager entry."""
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.close()

    async def close(self):
        """Close the HTTP client."""
        await self.client.aclose()

    @property
    def auth_mode(self) -> InstagramAuthMode:
        """Return configured authentication mode."""
        return self.settings.instagram_auth_mode

    def _account_id_not_configured_message(self) -> str:
        """Helpful error when no Instagram account id is configured."""
        if self.settings.is_instagram_login:
            return (
                "Instagram user ID not configured. Set INSTAGRAM_USER_ID (or "
                "INSTAGRAM_BUSINESS_ACCOUNT_ID) from GET /me?fields=user_id on "
                "graph.instagram.com, or omit it to auto-resolve via /me."
            )
        return (
            "Instagram business account ID not configured. Set "
            "INSTAGRAM_BUSINESS_ACCOUNT_ID from your Page-linked Instagram account."
        )

    async def _resolve_account_id(
        self, account_id: Optional[str] = None
    ) -> str:
        """
        Resolve the Instagram professional account id to use for Graph calls.

        Preference order: explicit argument → configured env id → Instagram Login
        /me?fields=user_id auto-resolve (instagram_login only).
        """
        if account_id:
            return account_id

        configured = self.settings.configured_account_id
        if configured:
            return configured

        if self.settings.is_instagram_login:
            data = await self._make_request(
                "GET",
                "me",
                params={"fields": "user_id,username"},
                use_cache=False,
            )
            # Meta may return a flat object or a data list depending on version.
            if isinstance(data.get("data"), list) and data["data"]:
                resolved = data["data"][0].get("user_id") or data["data"][0].get("id")
            else:
                resolved = data.get("user_id") or data.get("id")

            if not resolved:
                raise InstagramAPIError(
                    "Could not resolve Instagram user ID from /me. "
                    "Set INSTAGRAM_USER_ID explicitly."
                )

            # Cache on settings for subsequent calls in this process.
            self.settings.instagram_business_account_id = resolved
            self.settings.instagram_user_id = resolved
            logger.info(
                "Resolved Instagram user ID from /me",
                user_id=resolved,
                username=data.get("username"),
            )
            return resolved

        raise InstagramAPIError(self._account_id_not_configured_message())

    def _messaging_permission_hint(self) -> str:
        """Permission / App Review hint for messaging errors."""
        if self.settings.is_instagram_login:
            return (
                "\n\n⚠️  This error often means instagram_business_manage_messages "
                "is missing or needs Advanced Access from Meta via App Review. "
                "\n📖 See INSTAGRAM_DM_SETUP.md for the complete approval process."
            )
        return (
            "\n\n⚠️  This error indicates that instagram_manage_messages permission "
            "requires Advanced Access from Meta via App Review. "
            "\n📖 See INSTAGRAM_DM_SETUP.md for the complete approval process."
        )

    def _get_cache_key(self, endpoint: str, params: Dict[str, Any]) -> str:
        """Generate cache key for request."""
        param_str = urlencode(sorted(params.items()))
        return f"{endpoint}?{param_str}"

    def _is_cache_valid(self, cache_entry: Dict[str, Any]) -> bool:
        """Check if cache entry is still valid."""
        if not self.settings.cache_enabled:
            return False

        expires_at = cache_entry.get("expires_at")
        if not expires_at:
            return False

        return datetime.fromisoformat(expires_at) > datetime.utcnow()

    def _cache_response(self, key: str, data: Any) -> None:
        """Cache API response."""
        if not self.settings.cache_enabled:
            return

        expires_at = datetime.utcnow() + timedelta(
            seconds=self.settings.cache_ttl_seconds
        )
        self._cache[key] = {
            "data": data,
            "expires_at": expires_at.isoformat(),
            "cached_at": datetime.utcnow().isoformat(),
        }

    async def _validate_image_aspect_ratio(self, image_url: str) -> None:
        """
        Validate image aspect ratio against Instagram requirements.
        Raises InstagramAPIError if ratio is not supported.

        Instagram accepts:
        - Portrait: 4:5 (ratio 0.8)
        - Square: 1:1 (ratio 1.0)
        - Landscape: 1.91:1 (ratio 1.91)
        """
        try:
            # Download image to get dimensions
            response = await self.client.get(image_url)
            response.raise_for_status()

            # Open image and get dimensions
            image = Image.open(BytesIO(response.content))
            width, height = image.size
            ratio = width / height

            # Instagram accepted ratios with tolerance
            accepted_ratios = {
                "4:5 (portrait)": (0.8, 0.78, 0.82),  # 4:5 with ±2% tolerance
                "1:1 (square)": (1.0, 0.98, 1.02),  # 1:1 with ±2% tolerance
                "1.91:1 (landscape)": (1.91, 1.89, 1.93),  # 1.91:1 with ±2% tolerance
            }

            # Check if ratio matches any accepted ratio
            for ratio_name, (_target, min_ratio, max_ratio) in accepted_ratios.items():
                if min_ratio <= ratio <= max_ratio:
                    logger.debug(
                        "Image aspect ratio valid",
                        width=width,
                        height=height,
                        ratio=ratio,
                        accepted_as=ratio_name,
                    )
                    return

            # Ratio not accepted - build helpful error message
            error_msg = (
                f"Image aspect ratio {width}:{height} (ratio {ratio:.2f}) is not supported by Instagram.\n"
                f"Accepted ratios are:\n"
                f"  • 4:5 (portrait, ratio ~0.8)\n"
                f"  • 1:1 (square, ratio 1.0)\n"
                f"  • 1.91:1 (landscape, ratio ~1.91)\n"
                f"Please crop or resize your image to one of these ratios."
            )

            logger.warning(
                "Invalid image aspect ratio",
                width=width,
                height=height,
                ratio=ratio,
                url=image_url,
            )

            raise InstagramAPIError(error_msg)

        except httpx.HTTPError as e:
            logger.error(
                "Failed to download image for validation", error=str(e), url=image_url
            )
            raise InstagramAPIError(
                f"Failed to download image for validation: {str(e)}"
            )
        except Exception as e:
            if isinstance(e, InstagramAPIError):
                raise
            logger.error(
                "Failed to validate image aspect ratio", error=str(e), url=image_url
            )
            raise InstagramAPIError(f"Failed to validate image: {str(e)}")

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        use_cache: bool = True,
        use_facebook_api: bool = False,
    ) -> Dict[str, Any]:
        """
        Make HTTP request to Instagram API with rate limiting and error handling.

        Args:
            use_facebook_api: If True, use graph.facebook.com instead of graph.instagram.com.
                             Required for Instagram Direct Messaging (Messenger Platform API).
        """

        # Prepare request parameters
        if params is None:
            params = {}

        # Add access token to params
        params["access_token"] = self.access_token

        # Check cache first for GET requests
        cache_key = self._get_cache_key(endpoint, params)
        if method.upper() == "GET" and use_cache and cache_key in self._cache:
            cache_entry = self._cache[cache_key]
            if self._is_cache_valid(cache_entry):
                logger.debug("Cache hit", endpoint=endpoint)
                return cache_entry["data"]

        # Apply rate limiting
        async with self.throttler:
            # Choose base URL: Facebook for DMs, Instagram for everything else
            if use_facebook_api:
                base_url = "https://graph.facebook.com/v22.0"
            else:
                base_url = self.base_url

            url = f"{base_url}/{endpoint}"

            try:
                logger.debug(
                    "Making API request",
                    method=method,
                    endpoint=endpoint,
                    params=params,
                )

                if method.upper() == "GET":
                    response = await self.client.get(url, params=params)
                elif method.upper() == "POST":
                    if data:
                        response = await self.client.post(url, params=params, json=data)
                    else:
                        response = await self.client.post(url, params=params)
                else:
                    raise ValueError(f"Unsupported HTTP method: {method}")

                # Check for rate limiting
                if response.status_code == 429:
                    logger.warning("Rate limit exceeded", endpoint=endpoint)
                    raise RateLimitExceeded("Instagram API rate limit exceeded")

                # Parse response
                response_data = response.json()

                # Check for API errors
                if "error" in response_data:
                    error = response_data["error"]
                    error_msg = error.get("message", "Unknown error")
                    error_code = error.get("code")
                    error_subcode = error.get("error_subcode")

                    logger.error(
                        "Instagram API error",
                        error_message=error_msg,
                        error_code=error_code,
                        error_subcode=error_subcode,
                    )

                    raise InstagramAPIError(error_msg, error_code, error_subcode)

                # Cache successful GET responses
                if method.upper() == "GET" and use_cache:
                    self._cache_response(cache_key, response_data)

                logger.debug("API request successful", endpoint=endpoint)
                return response_data

            except httpx.RequestError as e:
                logger.error("HTTP request failed", error=str(e), endpoint=endpoint)
                raise InstagramAPIError(f"HTTP request failed: {str(e)}")
            except json.JSONDecodeError as e:
                logger.error("Failed to parse JSON response", error=str(e))
                raise InstagramAPIError(f"Invalid JSON response: {str(e)}")

    async def get_profile_info(
        self, account_id: Optional[str] = None
    ) -> InstagramProfile:
        """Get Instagram business profile information."""
        account_id = await self._resolve_account_id(account_id)

        fields = [
            "id",
            "username",
            "name",
            "biography",
            "website",
            "profile_picture_url",
            "followers_count",
            "follows_count",
            "media_count",
        ]

        params = {"fields": ",".join(fields)}

        try:
            data = await self._make_request("GET", account_id, params=params)
            # Instagram Login /me sometimes returns user_id instead of id.
            if "id" not in data and data.get("user_id"):
                data = {**data, "id": data["user_id"]}
            return InstagramProfile(**data)
        except Exception as e:
            logger.error("Failed to get profile info", error=str(e))
            raise InstagramAPIError(f"Failed to get profile info: {str(e)}")

    async def get_media_posts(
        self,
        account_id: Optional[str] = None,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[InstagramMedia]:
        """Get recent media posts from Instagram account."""
        account_id = await self._resolve_account_id(account_id)

        fields = [
            "id",
            "media_type",
            "media_url",
            "permalink",
            "thumbnail_url",
            "caption",
            "timestamp",
            "like_count",
            "comments_count",
        ]

        params = {
            "fields": ",".join(fields),
            "limit": min(limit, 100),  # Instagram API limit
        }

        if after:
            params["after"] = after

        try:
            data = await self._make_request("GET", f"{account_id}/media", params=params)
            media_list = []

            for item in data.get("data", []):
                # Convert timestamp to datetime
                if "timestamp" in item:
                    item["timestamp"] = datetime.fromisoformat(
                        item["timestamp"].replace("Z", "+00:00")
                    )

                media_list.append(InstagramMedia(**item))

            return media_list

        except Exception as e:
            logger.error("Failed to get media posts", error=str(e))
            raise InstagramAPIError(f"Failed to get media posts: {str(e)}")

    @staticmethod
    def _metrics_accepted_by_api(
        metrics: List[InsightMetric], error: InstagramAPIError
    ) -> Optional[List[InsightMetric]]:
        """Return the requested metrics that the API accepts for this media.

        Handles both Graph API error #100 rejections seen in practice:

        - unknown metric name: ``metric[5] must be one of the following
          values: reach, views, ...`` -> keep the requested metrics in that list;
        - metric not available for the media type: ``The Media Insights API does
          not support the ig_reels_avg_watch_time, reels_skip_rate metric for
          this media product type`` -> drop the named metrics (all rejected
          ones are listed comma-separated in a single message).

        Returns ``None`` when the error is not that kind of rejection, so the
        caller re-raises the original error.
        """
        if error.error_code != 100:
            return None
        message = error.message or ""
        match = _VALID_METRICS_RE.search(message)
        if match:
            valid = {name.strip() for name in match.group(1).split(",")}
            return [m for m in metrics if m.value in valid]
        match = _UNSUPPORTED_METRIC_RE.search(message)
        if match:
            rejected = {name.strip() for name in match.group(1).split(",")}
            return [m for m in metrics if m.value not in rejected]
        return None

    async def get_media_insights(
        self, media_id: str, metrics: Optional[List[InsightMetric]] = None
    ) -> List[MediaInsight]:
        """Get insights for a specific media post.

        The Graph API rejects the whole request (error #100) if any metric is
        unknown or not available for the media type - e.g. a reels-only metric
        on an image. In that case the rejected metrics are dropped and the
        request is retried with the remaining ones; the loop also covers the
        case of the API naming one metric per rejection, bounded by the number
        of requested metrics.
        """
        if not metrics:
            metrics = [
                InsightMetric.REACH,
                InsightMetric.LIKES,
                InsightMetric.COMMENTS,
                InsightMetric.SHARES,
                InsightMetric.SAVED,
                InsightMetric.VIEWS,
            ]

        remaining = list(metrics)

        try:
            while True:
                params = {"metric": ",".join([m.value for m in remaining])}
                try:
                    data = await self._make_request(
                        "GET", f"{media_id}/insights", params=params
                    )
                    break
                except InstagramAPIError as e:
                    accepted = self._metrics_accepted_by_api(remaining, e)
                    if (
                        accepted is None
                        or not accepted
                        or len(accepted) == len(remaining)
                    ):
                        raise
                    logger.warning(
                        "Dropping metrics rejected by Instagram API, retrying",
                        media_id=media_id,
                        dropped=sorted(m.value for m in remaining if m not in accepted),
                        kept=[m.value for m in accepted],
                    )
                    remaining = accepted

            insights = []

            for item in data.get("data", []):
                insights.append(MediaInsight(**item))

            return insights

        except Exception as e:
            logger.error(
                "Failed to get media insights", error=str(e), media_id=media_id
            )
            raise InstagramAPIError(f"Failed to get media insights: {str(e)}")

    async def publish_media(self, request: PublishMediaRequest) -> PublishMediaResponse:
        """Publish media to Instagram account."""
        account_id = await self._resolve_account_id()

        try:
            # Validate image aspect ratio before API call
            if request.image_url:
                await self._validate_image_aspect_ratio(str(request.image_url))
            # Note: Video validation would require different logic (not implemented yet)

            # Step 1: Create media container
            container_data = {
                "caption": request.caption or "",
            }

            if request.image_url:
                container_data["image_url"] = str(request.image_url)
            elif request.video_url:
                container_data["video_url"] = str(request.video_url)
            else:
                raise InstagramAPIError("Either image_url or video_url is required")

            if request.location_id:
                container_data["location_id"] = request.location_id

            container_response = await self._make_request(
                "POST", f"{account_id}/media", data=container_data
            )

            container_id = container_response["id"]

            # Step 2: Publish the media
            publish_data = {"creation_id": container_id}
            publish_response = await self._make_request(
                "POST", f"{account_id}/media_publish", data=publish_data
            )

            return PublishMediaResponse(id=publish_response["id"], success=True)

        except Exception as e:
            logger.error("Failed to publish media", error=str(e))
            raise InstagramAPIError(f"Failed to publish media: {str(e)}")

    async def get_account_pages(self) -> List[FacebookPage]:
        """Get Facebook pages connected to the account.

        Only available with Instagram API with Facebook Login (Page-linked).
        """
        if self.settings.is_instagram_login:
            raise InstagramAPIError(
                "get_account_pages requires INSTAGRAM_AUTH_MODE=facebook_login. "
                "Instagram Login does not use Facebook Pages. Use get_profile_info "
                "or set INSTAGRAM_USER_ID instead."
            )

        params = {"fields": "id,name,instagram_business_account"}

        try:
            data = await self._make_request("GET", "me/accounts", params=params)
            pages = []

            for item in data.get("data", []):
                pages.append(FacebookPage(**item))

            return pages

        except Exception as e:
            logger.error("Failed to get account pages", error=str(e))
            raise InstagramAPIError(f"Failed to get account pages: {str(e)}")

    async def get_account_insights(
        self,
        account_id: Optional[str] = None,
        metrics: Optional[List[str]] = None,
        period: InsightPeriod = InsightPeriod.DAY,
    ) -> List[AccountInsight]:
        """Get account-level insights."""
        account_id = await self._resolve_account_id(account_id)

        if not metrics:
            metrics = ["reach", "profile_views", "website_clicks"]

        params = {
            "metric": ",".join(metrics),
            "period": period.value,
            "metric_type": "total_value",  # Required for action metrics like website_clicks
        }

        try:
            data = await self._make_request(
                "GET", f"{account_id}/insights", params=params
            )
            insights = []

            for item in data.get("data", []):
                insights.append(AccountInsight(**item))

            return insights

        except Exception as e:
            logger.error("Failed to get account insights", error=str(e))
            raise InstagramAPIError(f"Failed to get account insights: {str(e)}")

    async def validate_access_token(self) -> Dict[str, Any]:
        """Validate the access token and return mode metadata."""
        fields = (
            "user_id,username,account_type"
            if self.settings.is_instagram_login
            else "id"
        )
        try:
            data = await self._make_request(
                "GET", "me", params={"fields": fields}, use_cache=False
            )
            result: Dict[str, Any] = {
                "valid": True,
                "auth_mode": self.settings.instagram_auth_mode.value,
                "api_base_url": self.settings.instagram_api_base_url,
            }
            if self.settings.is_instagram_login:
                user_id = data.get("user_id") or data.get("id")
                if isinstance(data.get("data"), list) and data["data"]:
                    user_id = data["data"][0].get("user_id") or user_id
                    result["username"] = data["data"][0].get("username")
                    result["account_type"] = data["data"][0].get("account_type")
                else:
                    result["username"] = data.get("username")
                    result["account_type"] = data.get("account_type")
                result["user_id"] = user_id
            else:
                result["id"] = data.get("id")
            return result
        except InstagramAPIError:
            return {
                "valid": False,
                "auth_mode": self.settings.instagram_auth_mode.value,
                "api_base_url": self.settings.instagram_api_base_url,
            }

    async def get_conversations(
        self, page_id: Optional[str] = None, limit: int = 25
    ) -> List[InstagramConversation]:
        """
        Get Instagram DM conversations.

        Facebook Login: uses Page conversations on graph.facebook.com.
        Instagram Login: uses /me/conversations (or /{ig-user-id}/conversations)
        on graph.instagram.com — no Facebook Page required.

        Permissions: instagram_manage_messages (FB) or
        instagram_business_manage_messages (IG Login).
        """
        fields = "id,updated_time,message_count"
        params = {"platform": "instagram", "fields": fields, "limit": min(limit, 100)}

        try:
            if self.settings.is_instagram_login:
                # page_id is ignored for Instagram Login; conversations are on
                # the IG professional account itself.
                endpoint = "me/conversations"
                if page_id:
                    logger.info(
                        "Ignoring page_id in Instagram Login mode; "
                        "using me/conversations",
                        page_id=page_id,
                    )
                data = await self._make_request(
                    "GET",
                    endpoint,
                    params=params,
                    use_facebook_api=False,
                )
            else:
                if not page_id:
                    pages = await self.get_account_pages()
                    if not pages:
                        raise InstagramAPIError(
                            "No Facebook pages found. Please connect a Facebook page "
                            "to your Instagram account, or switch to "
                            "INSTAGRAM_AUTH_MODE=instagram_login."
                        )
                    page_id = pages[0].id
                    logger.info(f"Using page ID: {page_id}")

                data = await self._make_request(
                    "GET",
                    f"{page_id}/conversations",
                    params=params,
                    use_facebook_api=True,  # FB Login DMs use graph.facebook.com
                )

            conversations = []

            for item in data.get("data", []):
                conversations.append(InstagramConversation(**item))

            logger.info(f"Retrieved {len(conversations)} conversations")
            return conversations

        except InstagramAPIError as e:
            logger.error("Failed to get conversations", error=str(e))
            error_msg = str(e)
            if (
                "#2" in error_msg
                or "unavailable" in error_msg.lower()
                or "temporarily" in error_msg.lower()
            ):
                error_msg += self._messaging_permission_hint()
            raise InstagramAPIError(error_msg)
        except Exception as e:
            logger.error("Failed to get conversations", error=str(e))
            raise InstagramAPIError(f"Failed to get conversations: {str(e)}")

    async def get_conversation_messages(
        self, conversation_id: str, limit: int = 25
    ) -> List[InstagramMessage]:
        """
        Get messages from a specific Instagram DM conversation.

        Host follows auth mode (Facebook Graph for FB Login DMs,
        Instagram Graph for Instagram Login).
        """
        fields = "id,from,to,message,created_time,attachments"
        params = {
            "fields": "messages{" + fields + "}",
            "limit": min(limit, 100),
        }

        try:
            data = await self._make_request(
                "GET",
                conversation_id,
                params=params,
                use_facebook_api=self.settings.is_facebook_login,
            )
            messages = []

            for item in data.get("messages", {}).get("data", []):
                messages.append(InstagramMessage(**item))

            logger.info(
                f"Retrieved {len(messages)} messages from conversation {conversation_id}"
            )
            return messages

        except InstagramAPIError as e:
            logger.error(
                "Failed to get conversation messages",
                error=str(e),
                conversation_id=conversation_id,
            )
            error_msg = str(e)
            if (
                "#2" in error_msg
                or "unavailable" in error_msg.lower()
                or "temporarily" in error_msg.lower()
            ):
                error_msg += self._messaging_permission_hint()
            raise InstagramAPIError(error_msg)
        except Exception as e:
            logger.error(
                "Failed to get conversation messages",
                error=str(e),
                conversation_id=conversation_id,
            )
            raise InstagramAPIError(f"Failed to get conversation messages: {str(e)}")

    async def send_dm(self, request: SendDMRequest) -> SendDMResponse:
        """
        Send Instagram direct message.

        IMPORTANT:
        - Facebook Login: instagram_manage_messages (often Advanced Access)
        - Instagram Login: instagram_business_manage_messages on graph.instagram.com
        - Can only reply within 24 hours of user's last message (standard window)
        - Recipient must have initiated conversation first
        """
        message_data = {
            "recipient": {"id": request.recipient_id},
            "message": {"text": request.message},
        }

        try:
            if self.settings.is_instagram_login:
                account_id = await self._resolve_account_id()
                data = await self._make_request(
                    "POST",
                    f"{account_id}/messages",
                    data=message_data,
                    use_facebook_api=False,
                )
            else:
                data = await self._make_request(
                    "POST",
                    "me/messages",
                    data=message_data,
                    use_facebook_api=True,
                )

            return SendDMResponse(
                message_id=data.get("message_id", ""),
                recipient_id=request.recipient_id,
                success=True,
            )

        except InstagramAPIError as e:
            logger.error(
                "Failed to send DM", error=str(e), recipient=request.recipient_id
            )
            error_msg = str(e)
            if (
                "#2" in error_msg
                or "unavailable" in error_msg.lower()
                or "temporarily" in error_msg.lower()
                or "permissions" in error_msg.lower()
                or "access" in error_msg.lower()
            ):
                error_msg += self._messaging_permission_hint()
            raise InstagramAPIError(error_msg)
        except Exception as e:
            logger.error(
                "Failed to send DM", error=str(e), recipient=request.recipient_id
            )
            raise InstagramAPIError(f"Failed to send DM: {str(e)}")

    def get_rate_limit_info(self) -> RateLimitInfo:
        """Get current rate limit information."""
        # This is a simplified implementation
        # In a real implementation, you'd track actual usage
        return RateLimitInfo(
            app_id=self.settings.facebook_app_id or "instagram_login",
            call_count=0,  # Would track actual calls
            total_cputime=0,
            total_time=0,
        )
