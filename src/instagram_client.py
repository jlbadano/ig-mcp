"""
Instagram API client for MCP server.
"""

import asyncio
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
    BusinessDiscoveryMedia,
    BusinessDiscoveryResult,
    CarouselItemType,
    ContainerStatus,
    ContentPublishingLimit,
    DebugTokenResponse,
    DeleteCommentResponse,
    FacebookPage,
    HashtagMedia,
    HashtagSearchResult,
    HideCommentResponse,
    InsightMetric,
    InsightPeriod,
    InstagramComment,
    InstagramConversation,
    InstagramMedia,
    InstagramMessage,
    InstagramProfile,
    MediaInsight,
    PublishCarouselRequest,
    PublishMediaRequest,
    PublishMediaResponse,
    PublishReelRequest,
    PublishStoryRequest,
    RateLimitInfo,
    ReplyToCommentRequest,
    ReplyToCommentResponse,
    SendDMRequest,
    SendDMResponse,
    SetMediaCommentsEnabledResponse,
    StoryMedia,
    TaggedMedia,
    TokenExchangeResponse,
)
from .security_utils import (
    assert_safe_outbound_url,
    redact_sensitive_params,
    validate_graph_endpoint,
)

# Container processing budgets (seconds). Meta recommends polling about once
# per minute for videos, for no more than ~5 minutes.
IMAGE_PROCESSING_TIMEOUT_SECONDS = 30
VIDEO_PROCESSING_TIMEOUT_SECONDS = 300
CONTAINER_POLL_INTERVAL_SECONDS = 5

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

    async def _resolve_account_id(self, account_id: Optional[str] = None) -> str:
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

    def _comments_permission_hint(self) -> str:
        """Permission hint for comment moderation errors."""
        if self.settings.is_instagram_login:
            return (
                "\n\n⚠️  Comment tools need instagram_business_manage_comments "
                "(plus instagram_business_basic). Request it on your Instagram "
                "Login Meta app."
            )
        return (
            "\n\n⚠️  Comment tools need instagram_manage_comments "
            "(and typically pages_read_engagement) on your Facebook Login app."
        )

    def _get_cache_key(self, endpoint: str, params: Dict[str, Any]) -> str:
        """Generate cache key for request (secrets excluded)."""
        safe_params = {
            k: v
            for k, v in params.items()
            if str(k).lower()
            not in {
                "access_token",
                "input_token",
                "fb_exchange_token",
                "client_secret",
                "app_secret",
            }
        }
        param_str = urlencode(sorted((k, str(v)) for k, v in safe_params.items()))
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
            # Download image to get dimensions (SSRF-safe HTTPS + public hosts only)
            safe_url = assert_safe_outbound_url(image_url, field_name="image_url")
            response = await self.client.get(safe_url, follow_redirects=False)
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

        except ValueError as e:
            # SSRF / URL policy violations from assert_safe_outbound_url
            raise InstagramAPIError(str(e)) from e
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

        # Prepare request parameters (copy so callers' dicts are not mutated)
        params = dict(params or {})
        params["access_token"] = self.access_token

        try:
            safe_endpoint = validate_graph_endpoint(endpoint)
        except ValueError as exc:
            raise InstagramAPIError(str(exc)) from exc

        # Check cache first for GET requests
        cache_key = self._get_cache_key(safe_endpoint, params)
        if method.upper() == "GET" and use_cache and cache_key in self._cache:
            cache_entry = self._cache[cache_key]
            if self._is_cache_valid(cache_entry):
                logger.debug("Cache hit", endpoint=safe_endpoint)
                return cache_entry["data"]

        # Apply rate limiting
        async with self.throttler:
            # Choose base URL: Facebook for DMs, Instagram for everything else
            if use_facebook_api:
                base_url = "https://graph.facebook.com/v22.0"
            else:
                base_url = self.base_url

            url = f"{base_url}/{safe_endpoint}"

            try:
                logger.debug(
                    "Making API request",
                    method=method,
                    endpoint=safe_endpoint,
                    params=redact_sensitive_params(params),
                )

                method_upper = method.upper()
                if method_upper == "GET":
                    response = await self.client.get(url, params=params)
                elif method_upper == "POST":
                    if data:
                        response = await self.client.post(url, params=params, json=data)
                    else:
                        response = await self.client.post(url, params=params)
                elif method_upper == "DELETE":
                    response = await self.client.delete(url, params=params)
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

    # Default fields for comment list / get (username needs manage_comments).
    _COMMENT_FIELDS = (
        "id,text,timestamp,username,like_count,hidden,parent_id,"
        "from{id,username},media{id,media_product_type}"
    )

    async def get_media_comments(
        self,
        media_id: str,
        *,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[InstagramComment]:
        """List comments on an IG Media object."""
        params: Dict[str, Any] = {
            "fields": self._COMMENT_FIELDS,
            "limit": min(max(limit, 1), 100),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET",
                f"{media_id}/comments",
                params=params,
                use_cache=False,
            )
            return [InstagramComment(**item) for item in data.get("data", [])]
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to get media comments: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to get media comments", error=str(e), media_id=media_id
            )
            raise InstagramAPIError(f"Failed to get media comments: {str(e)}")

    async def get_comment(
        self, comment_id: str, *, include_replies: bool = False
    ) -> InstagramComment:
        """Get a single IG Comment by id."""
        fields = self._COMMENT_FIELDS
        if include_replies:
            fields = f"{fields},replies{{{self._COMMENT_FIELDS}}}"

        try:
            data = await self._make_request(
                "GET",
                comment_id,
                params={"fields": fields},
                use_cache=False,
            )
            return InstagramComment(**data)
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to get comment: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error("Failed to get comment", error=str(e), comment_id=comment_id)
            raise InstagramAPIError(f"Failed to get comment: {str(e)}")

    async def get_comment_replies(
        self,
        comment_id: str,
        *,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[InstagramComment]:
        """List replies on an IG Comment."""
        params: Dict[str, Any] = {
            "fields": self._COMMENT_FIELDS,
            "limit": min(max(limit, 1), 100),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET",
                f"{comment_id}/replies",
                params=params,
                use_cache=False,
            )
            return [InstagramComment(**item) for item in data.get("data", [])]
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to get comment replies: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to get comment replies", error=str(e), comment_id=comment_id
            )
            raise InstagramAPIError(f"Failed to get comment replies: {str(e)}")

    async def reply_to_comment(
        self, request: ReplyToCommentRequest
    ) -> ReplyToCommentResponse:
        """Reply to an IG Comment (creates a child comment)."""
        try:
            data = await self._make_request(
                "POST",
                f"{request.comment_id}/replies",
                data={"message": request.message},
                use_cache=False,
            )
            reply_id = data.get("id")
            if not reply_id:
                raise InstagramAPIError("Reply succeeded but no comment id returned")
            return ReplyToCommentResponse(
                id=str(reply_id), parent_id=request.comment_id
            )
        except InstagramAPIError as e:
            if "Reply succeeded" in e.message:
                raise
            raise InstagramAPIError(
                f"Failed to reply to comment: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to reply to comment",
                error=str(e),
                comment_id=request.comment_id,
            )
            raise InstagramAPIError(f"Failed to reply to comment: {str(e)}")

    async def hide_comment(
        self, comment_id: str, *, hide: bool = True
    ) -> HideCommentResponse:
        """Hide or unhide an IG Comment (media owner only)."""
        try:
            data = await self._make_request(
                "POST",
                comment_id,
                params={"hide": "true" if hide else "false"},
                use_cache=False,
            )
            success = bool(data.get("success", True))
            return HideCommentResponse(
                success=success, comment_id=comment_id, hidden=hide
            )
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to {'hide' if hide else 'unhide'} comment: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to hide/unhide comment",
                error=str(e),
                comment_id=comment_id,
                hide=hide,
            )
            raise InstagramAPIError(f"Failed to hide/unhide comment: {str(e)}")

    async def delete_comment(self, comment_id: str) -> DeleteCommentResponse:
        """Delete an IG Comment (media owner only; irreversible)."""
        try:
            data = await self._make_request(
                "DELETE",
                comment_id,
                use_cache=False,
            )
            success = bool(data.get("success", True))
            return DeleteCommentResponse(success=success, comment_id=comment_id)
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to delete comment: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to delete comment", error=str(e), comment_id=comment_id
            )
            raise InstagramAPIError(f"Failed to delete comment: {str(e)}")

    async def set_media_comments_enabled(
        self, media_id: str, *, comment_enabled: bool
    ) -> SetMediaCommentsEnabledResponse:
        """Enable or disable comments on an IG Media object."""
        try:
            data = await self._make_request(
                "POST",
                media_id,
                params={"comment_enabled": "true" if comment_enabled else "false"},
                use_cache=False,
            )
            success = bool(data.get("success", True))
            return SetMediaCommentsEnabledResponse(
                success=success,
                media_id=media_id,
                comment_enabled=comment_enabled,
            )
        except InstagramAPIError as e:
            raise InstagramAPIError(
                f"Failed to set media comment_enabled: {e.message}"
                f"{self._comments_permission_hint()}",
                e.error_code,
                e.error_subcode,
            )
        except Exception as e:
            logger.error(
                "Failed to set media comments enabled",
                error=str(e),
                media_id=media_id,
            )
            raise InstagramAPIError(f"Failed to set media comments enabled: {str(e)}")

    async def get_container_status(self, container_id: str) -> ContainerStatus:
        """Check media container processing status."""
        data = await self._make_request(
            "GET",
            container_id,
            params={"fields": "id,status_code,status"},
            use_cache=False,
        )
        return ContainerStatus(
            id=str(data.get("id", container_id)),
            status_code=data.get("status_code"),
            status=data.get("status"),
        )

    async def _wait_for_container(
        self,
        container_id: str,
        *,
        max_wait_seconds: int = IMAGE_PROCESSING_TIMEOUT_SECONDS,
        poll_interval_seconds: float = CONTAINER_POLL_INTERVAL_SECONDS,
    ) -> ContainerStatus:
        """Poll container status_code until FINISHED or a terminal failure."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_wait_seconds
        last_status: Optional[str] = None
        attempt = 0

        while True:
            status = await self.get_container_status(container_id)
            last_status = status.status_code
            logger.debug(
                "Container status poll",
                container_id=container_id,
                status_code=status.status_code,
                attempt=attempt,
            )

            if status.status_code == "FINISHED":
                return status
            if status.status_code == "ERROR":
                raise InstagramAPIError(
                    f"Media container {container_id} failed processing (ERROR)"
                )
            if status.status_code == "EXPIRED":
                raise InstagramAPIError(
                    f"Media container {container_id} expired before publish "
                    "(must publish within 24 hours)"
                )
            if status.status_code == "PUBLISHED":
                raise InstagramAPIError(
                    f"Media container {container_id} is already published"
                )
            if status.status_code and status.status_code != "IN_PROGRESS":
                raise InstagramAPIError(
                    f"Unexpected container status_code: {status.status_code}"
                )

            remaining = deadline - loop.time()
            if remaining <= 0:
                raise InstagramAPIError(
                    f"Container {container_id} processing timed out after "
                    f"{max_wait_seconds}s (last status: {last_status or 'unknown'})"
                )

            await asyncio.sleep(min(poll_interval_seconds, remaining))
            attempt += 1

    async def _create_media_container(
        self, account_id: str, container_params: Dict[str, Any]
    ) -> str:
        """Create a media container; return its id."""
        # Graph publish fields travel as query/form params (flat), not JSON body.
        response = await self._make_request(
            "POST", f"{account_id}/media", params=container_params, use_cache=False
        )
        container_id = response.get("id")
        if not container_id:
            raise InstagramAPIError("Container creation did not return an id")
        return str(container_id)

    async def _publish_container(
        self,
        account_id: str,
        container_id: str,
        *,
        wait: bool,
        video: bool,
        media_product_type: Optional[str] = None,
    ) -> PublishMediaResponse:
        """Optionally wait for processing, then publish the container."""
        if wait:
            await self._wait_for_container(
                container_id,
                max_wait_seconds=(
                    VIDEO_PROCESSING_TIMEOUT_SECONDS
                    if video
                    else IMAGE_PROCESSING_TIMEOUT_SECONDS
                ),
            )

        publish_response = await self._make_request(
            "POST",
            f"{account_id}/media_publish",
            params={"creation_id": container_id},
            use_cache=False,
        )
        media_id = publish_response.get("id")
        if not media_id:
            raise InstagramAPIError("media_publish did not return a media id")

        return PublishMediaResponse(
            id=str(media_id),
            status="published",
            container_id=container_id,
            media_product_type=media_product_type,
        )

    async def publish_media(self, request: PublishMediaRequest) -> PublishMediaResponse:
        """Publish a feed photo, or a video as a Reel shared to feed.

        Video posts use media_type=REELS (Meta retired legacy VIDEO for feed
        publishing). Prefer publish_reel for Reels-specific options.
        """
        account_id = await self._resolve_account_id()

        try:
            container_params: Dict[str, Any] = {}
            is_video = False

            if request.image_url:
                await self._validate_image_aspect_ratio(str(request.image_url))
                container_params["image_url"] = str(request.image_url)
                if request.alt_text:
                    container_params["alt_text"] = request.alt_text
            else:
                is_video = True
                container_params["video_url"] = str(request.video_url)
                container_params["media_type"] = "REELS"
                container_params["share_to_feed"] = "true"

            if request.caption:
                container_params["caption"] = request.caption
            if request.location_id:
                container_params["location_id"] = request.location_id

            container_id = await self._create_media_container(
                account_id, container_params
            )
            return await self._publish_container(
                account_id,
                container_id,
                wait=True,
                video=is_video,
                media_product_type="REELS" if is_video else "FEED",
            )

        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to publish media", error=str(e))
            raise InstagramAPIError(f"Failed to publish media: {str(e)}")

    async def publish_reel(self, request: PublishReelRequest) -> PublishMediaResponse:
        """Publish an Instagram Reel (short video)."""
        account_id = await self._resolve_account_id()

        try:
            container_params: Dict[str, Any] = {
                "video_url": str(request.video_url),
                "media_type": "REELS",
                "share_to_feed": "true" if request.share_to_feed else "false",
            }
            if request.caption:
                container_params["caption"] = request.caption
            if request.cover_url:
                container_params["cover_url"] = str(request.cover_url)
            if request.thumb_offset is not None:
                container_params["thumb_offset"] = request.thumb_offset
            if request.location_id:
                container_params["location_id"] = request.location_id

            container_id = await self._create_media_container(
                account_id, container_params
            )
            return await self._publish_container(
                account_id,
                container_id,
                wait=request.wait_for_processing,
                video=True,
                media_product_type="REELS",
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to publish reel", error=str(e))
            raise InstagramAPIError(f"Failed to publish reel: {str(e)}")

    async def publish_story(self, request: PublishStoryRequest) -> PublishMediaResponse:
        """Publish an Instagram Story (expires after ~24 hours)."""
        account_id = await self._resolve_account_id()

        try:
            container_params: Dict[str, Any] = {"media_type": "STORIES"}
            is_video = False

            if request.image_url:
                await self._validate_image_aspect_ratio(str(request.image_url))
                container_params["image_url"] = str(request.image_url)
            else:
                is_video = True
                container_params["video_url"] = str(request.video_url)

            container_id = await self._create_media_container(
                account_id, container_params
            )
            return await self._publish_container(
                account_id,
                container_id,
                wait=request.wait_for_processing,
                video=is_video,
                media_product_type="STORY",
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to publish story", error=str(e))
            raise InstagramAPIError(f"Failed to publish story: {str(e)}")

    async def publish_carousel(
        self, request: PublishCarouselRequest
    ) -> PublishMediaResponse:
        """Publish a carousel album (2–10 image/video children)."""
        account_id = await self._resolve_account_id()

        try:
            child_ids: List[str] = []
            has_video = False

            for item in request.items:
                child_params: Dict[str, Any] = {"is_carousel_item": "true"}
                if item.type == CarouselItemType.IMAGE:
                    await self._validate_image_aspect_ratio(str(item.url))
                    child_params["image_url"] = str(item.url)
                    if item.alt_text:
                        child_params["alt_text"] = item.alt_text
                else:
                    has_video = True
                    child_params["video_url"] = str(item.url)
                    child_params["media_type"] = "VIDEO"

                child_id = await self._create_media_container(account_id, child_params)
                if request.wait_for_processing:
                    await self._wait_for_container(
                        child_id,
                        max_wait_seconds=(
                            VIDEO_PROCESSING_TIMEOUT_SECONDS
                            if item.type == CarouselItemType.VIDEO
                            else IMAGE_PROCESSING_TIMEOUT_SECONDS
                        ),
                    )
                child_ids.append(child_id)

            parent_params: Dict[str, Any] = {
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
            }
            if request.caption:
                parent_params["caption"] = request.caption
            if request.location_id:
                parent_params["location_id"] = request.location_id

            container_id = await self._create_media_container(account_id, parent_params)
            return await self._publish_container(
                account_id,
                container_id,
                wait=request.wait_for_processing,
                video=has_video,
                media_product_type="CAROUSEL",
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to publish carousel", error=str(e))
            raise InstagramAPIError(f"Failed to publish carousel: {str(e)}")

    def _require_facebook_login(self, feature: str, *, detail: str) -> None:
        """Raise when a Meta edge needs Page-linked Facebook Login."""
        if self.settings.is_instagram_login:
            raise InstagramAPIError(
                f"{feature} requires INSTAGRAM_AUTH_MODE=facebook_login. {detail}"
            )

    def _require_facebook_login_hashtags(self) -> None:
        """Hashtag search is Facebook Login only (Meta platform gap)."""
        self._require_facebook_login(
            "Hashtag tools",
            detail=(
                "Meta does not support ig_hashtag_search / recent_media / top_media "
                "with Instagram Login. Use a Page-linked Facebook Login app, or "
                "analyze hashtags from your own captions via the hashtag_analysis "
                "prompt. Feature needs Instagram Public Content Access App Review."
            ),
        )

    @staticmethod
    def _normalize_hashtag_query(query: str) -> str:
        """Strip leading # and whitespace from a hashtag query."""
        name = (query or "").strip()
        if name.startswith("#"):
            name = name[1:]
        name = name.strip()
        if not name:
            raise InstagramAPIError("Hashtag query must not be empty")
        if " " in name:
            raise InstagramAPIError(
                "Hashtag query must be a single tag without spaces " f"(got {query!r})"
            )
        return name

    @staticmethod
    def _normalize_discovery_username(username: str) -> str:
        """Strip @ and validate an Instagram username for business_discovery."""
        name = (username or "").strip()
        if name.startswith("@"):
            name = name[1:]
        name = name.strip()
        if not name:
            raise InstagramAPIError("target_username must not be empty")
        if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", name):
            raise InstagramAPIError(
                "target_username must be 1–30 chars of letters, digits, "
                f"periods, or underscores (got {username!r})"
            )
        return name

    _HASHTAG_MEDIA_FIELDS = (
        "id,media_type,media_url,permalink,caption,timestamp,"
        "like_count,comments_count"
    )
    _STORY_MEDIA_FIELDS = (
        "id,media_type,media_product_type,media_url,permalink,"
        "thumbnail_url,caption,timestamp"
    )
    _TAGGED_MEDIA_FIELDS = (
        "id,username,media_type,media_url,permalink,caption,timestamp,"
        "like_count,comments_count"
    )
    _BUSINESS_DISCOVERY_PROFILE_FIELDS = (
        "id,username,name,biography,website,profile_picture_url,"
        "followers_count,media_count"
    )
    _BUSINESS_DISCOVERY_MEDIA_FIELDS = (
        "id,caption,media_type,media_url,permalink,timestamp,"
        "like_count,comments_count,view_count"
    )

    async def search_hashtag(
        self, query: str, *, account_id: Optional[str] = None
    ) -> HashtagSearchResult:
        """Resolve a hashtag name to a global IG Hashtag ID (Facebook Login)."""
        self._require_facebook_login_hashtags()
        name = self._normalize_hashtag_query(query)
        user_id = await self._resolve_account_id(account_id)

        try:
            data = await self._make_request(
                "GET",
                "ig_hashtag_search",
                params={"user_id": user_id, "q": name},
                use_cache=False,
            )
            items = data.get("data") or []
            if not items or not items[0].get("id"):
                raise InstagramAPIError(f"No hashtag ID found for #{name}")
            return HashtagSearchResult(
                id=str(items[0]["id"]),
                name=name,
                note=(
                    "Hashtag IDs are global/static. Unique hashtag queries are "
                    "limited to ~30 per 7 days (Public Content Access)."
                ),
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to search hashtag", error=str(e), query=name)
            raise InstagramAPIError(f"Failed to search hashtag: {str(e)}")

    async def get_hashtag_recent_media(
        self,
        hashtag_id: str,
        *,
        account_id: Optional[str] = None,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[HashtagMedia]:
        """Public media tagged with a hashtag from the last ~24 hours."""
        self._require_facebook_login_hashtags()
        user_id = await self._resolve_account_id(account_id)
        params: Dict[str, Any] = {
            "user_id": user_id,
            "fields": self._HASHTAG_MEDIA_FIELDS,
            "limit": min(max(limit, 1), 50),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET",
                f"{hashtag_id}/recent_media",
                params=params,
                use_cache=False,
            )
            return [HashtagMedia(**item) for item in data.get("data", [])]
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error(
                "Failed to get hashtag recent media",
                error=str(e),
                hashtag_id=hashtag_id,
            )
            raise InstagramAPIError(f"Failed to get hashtag recent media: {str(e)}")

    async def get_hashtag_top_media(
        self,
        hashtag_id: str,
        *,
        account_id: Optional[str] = None,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[HashtagMedia]:
        """Most popular public media for a hashtag (Facebook Login)."""
        self._require_facebook_login_hashtags()
        user_id = await self._resolve_account_id(account_id)
        params: Dict[str, Any] = {
            "user_id": user_id,
            "fields": self._HASHTAG_MEDIA_FIELDS,
            "limit": min(max(limit, 1), 50),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET",
                f"{hashtag_id}/top_media",
                params=params,
                use_cache=False,
            )
            return [HashtagMedia(**item) for item in data.get("data", [])]
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error(
                "Failed to get hashtag top media", error=str(e), hashtag_id=hashtag_id
            )
            raise InstagramAPIError(f"Failed to get hashtag top media: {str(e)}")

    async def get_content_publishing_limit(
        self,
        *,
        account_id: Optional[str] = None,
        since: Optional[int] = None,
    ) -> ContentPublishingLimit:
        """Return current content publishing quota usage (both auth modes)."""
        user_id = await self._resolve_account_id(account_id)
        params: Dict[str, Any] = {"fields": "quota_usage,config"}
        if since is not None:
            params["since"] = int(since)

        try:
            data = await self._make_request(
                "GET",
                f"{user_id}/content_publishing_limit",
                params=params,
                use_cache=False,
            )
            rows = data.get("data") or []
            if not rows:
                raise InstagramAPIError(
                    "content_publishing_limit returned no quota rows"
                )
            row = rows[0]
            config = row.get("config") or {}
            return ContentPublishingLimit(
                quota_usage=int(row.get("quota_usage", 0)),
                quota_total=config.get("quota_total"),
                quota_duration=config.get("quota_duration"),
                note=(
                    "Quota is a rolling window (see quota_duration seconds). "
                    "Read quota_total from the API — do not hard-code the limit."
                ),
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to get content publishing limit", error=str(e))
            raise InstagramAPIError(f"Failed to get content publishing limit: {str(e)}")

    async def get_stories(
        self,
        *,
        account_id: Optional[str] = None,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[StoryMedia]:
        """List live Stories (last ~24h). Facebook Login only."""
        self._require_facebook_login(
            "get_stories",
            detail=(
                "Meta documents GET /{ig-user-id}/stories for Facebook Login "
                "(instagram_basic + pages_read_engagement). Instagram Login cannot "
                "list live Stories; use media IDs returned by publish_story and "
                "get_story_insights / get_media_insights while they are live."
            ),
        )
        user_id = await self._resolve_account_id(account_id)
        params: Dict[str, Any] = {
            "fields": self._STORY_MEDIA_FIELDS,
            "limit": min(max(limit, 1), 50),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET", f"{user_id}/stories", params=params, use_cache=False
            )
            return [StoryMedia(**item) for item in data.get("data", [])]
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to get stories", error=str(e))
            raise InstagramAPIError(f"Failed to get stories: {str(e)}")

    async def get_story_insights(
        self,
        media_id: str,
        metrics: Optional[List[InsightMetric]] = None,
    ) -> List[MediaInsight]:
        """Insights for a live Story media ID (available ~24h).

        Works in both auth modes when you already have the Story media ID
        (from get_stories or publish_story). Defaults to Story-oriented metrics.
        """
        if not media_id or not str(media_id).strip():
            raise InstagramAPIError("media_id must not be empty")
        if not metrics:
            metrics = [
                InsightMetric.REACH,
                InsightMetric.VIEWS,
                InsightMetric.REPLIES,
                InsightMetric.SHARES,
                InsightMetric.NAVIGATION,
            ]
        return await self.get_media_insights(media_id, metrics)

    async def get_tagged_media(
        self,
        *,
        account_id: Optional[str] = None,
        limit: int = 25,
        after: Optional[str] = None,
    ) -> List[TaggedMedia]:
        """Media where this account was photo-tagged (/{ig-user-id}/tags).

        Facebook Login only — Instagram Login cannot access tagging.
        This is photo-tags, not caption @mentions.
        """
        self._require_facebook_login(
            "get_tagged_media",
            detail=(
                "Meta Instagram Login docs state that setup cannot access tagging. "
                "Use Facebook Login with instagram_basic, instagram_manage_comments, "
                "and pages_read_engagement. This edge is photo-tags (/{id}/tags), "
                "not caption @mentions."
            ),
        )
        user_id = await self._resolve_account_id(account_id)
        params: Dict[str, Any] = {
            "fields": self._TAGGED_MEDIA_FIELDS,
            "limit": min(max(limit, 1), 50),
        }
        if after:
            params["after"] = after

        try:
            data = await self._make_request(
                "GET", f"{user_id}/tags", params=params, use_cache=False
            )
            return [TaggedMedia(**item) for item in data.get("data", [])]
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error("Failed to get tagged media", error=str(e))
            raise InstagramAPIError(f"Failed to get tagged media: {str(e)}")

    async def business_discovery(
        self,
        target_username: str,
        *,
        account_id: Optional[str] = None,
        include_media: bool = False,
        media_limit: int = 25,
        after: Optional[str] = None,
    ) -> BusinessDiscoveryResult:
        """Public data about another Business/Creator via business_discovery.

        Facebook Login only. Uses Meta's required field form:
        ``business_discovery.username(<target>){...}`` on the querying IG User.
        """
        self._require_facebook_login(
            "business_discovery",
            detail=(
                "Meta documents business_discovery for Instagram API with Facebook "
                "Login only (instagram_basic, instagram_manage_insights, "
                "pages_read_engagement). Personal accounts and age-gated businesses "
                "are not returned."
            ),
        )
        username = self._normalize_discovery_username(target_username)
        user_id = await self._resolve_account_id(account_id)

        media_limit = min(max(media_limit, 1), 50)
        expansion = self._BUSINESS_DISCOVERY_PROFILE_FIELDS
        if include_media:
            media_mods = f"limit({media_limit})"
            if after:
                # Reject cursors that could break field expansion syntax.
                if not re.fullmatch(r"[A-Za-z0-9_=-]+", after):
                    raise InstagramAPIError(
                        "after cursor contains unsupported characters"
                    )
                media_mods += f".after({after})"
            expansion = (
                f"{expansion},"
                f"media.{media_mods}{{{self._BUSINESS_DISCOVERY_MEDIA_FIELDS}}}"
            )

        # Critical: username MUST be in the field path (mcpware omitted this).
        fields = f"business_discovery.username({username}){{{expansion}}}"

        try:
            data = await self._make_request(
                "GET",
                user_id,
                params={"fields": fields},
                use_cache=False,
            )
            discovered = data.get("business_discovery")
            if not discovered:
                raise InstagramAPIError(
                    f"No business_discovery data for @{username} "
                    "(account may be personal, age-gated, or not found)"
                )

            media_items: Optional[List[BusinessDiscoveryMedia]] = None
            media_paging: Optional[Dict[str, Any]] = None
            media_edge = discovered.pop("media", None)
            if isinstance(media_edge, dict):
                media_items = [
                    BusinessDiscoveryMedia(**item)
                    for item in media_edge.get("data", [])
                ]
                paging = media_edge.get("paging") or {}
                cursors = paging.get("cursors") or {}
                if cursors:
                    media_paging = cursors

            return BusinessDiscoveryResult(
                **{k: v for k, v in discovered.items() if k != "media"},
                media=media_items,
                media_paging=media_paging,
                queried_by_account_id=str(data.get("id") or user_id),
                note=(
                    "Public Business/Creator fields only. Nested media uses "
                    "view_count (Business Discovery), not insights views."
                ),
            )
        except InstagramAPIError:
            raise
        except Exception as e:
            logger.error(
                "Failed business_discovery", error=str(e), target_username=username
            )
            raise InstagramAPIError(f"Failed business_discovery: {str(e)}")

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

    def _require_app_credentials(self, *, need_app_id: bool = True) -> None:
        """Ensure Meta app id/secret are configured for token tooling."""
        missing = []
        if need_app_id and not self.settings.facebook_app_id:
            missing.append("FACEBOOK_APP_ID")
        if not self.settings.facebook_app_secret:
            missing.append("FACEBOOK_APP_SECRET")
        if missing:
            raise InstagramAPIError(
                "Token tools require "
                + ", ".join(missing)
                + ". Set them in the environment (needed for token exchange / "
                "debug even in instagram_login mode)."
            )

    def _apply_access_token(self, new_token: str) -> None:
        """Update in-memory token used by this client process."""
        self.access_token = new_token
        self.settings.instagram_access_token = new_token
        # Drop cached Graph responses that may have been fetched with the old token.
        self._cache.clear()
        logger.info("Applied new access token in memory for this process")

    async def _oauth_get(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """GET an OAuth/token endpoint that is not a standard Graph node path."""
        async with self.throttler:
            try:
                response = await self.client.get(url, params=params)
                if response.status_code == 429:
                    raise RateLimitExceeded("Instagram API rate limit exceeded")
                data = response.json()
                if "error" in data:
                    error = data["error"]
                    raise InstagramAPIError(
                        error.get("message", "Unknown OAuth error"),
                        error.get("code"),
                        error.get("error_subcode"),
                    )
                return data
            except httpx.RequestError as e:
                raise InstagramAPIError(f"HTTP request failed: {str(e)}")
            except json.JSONDecodeError as e:
                raise InstagramAPIError(f"Invalid JSON response: {str(e)}")

    async def exchange_access_token(
        self,
        *,
        short_lived_token: Optional[str] = None,
        apply_in_memory: bool = True,
    ) -> TokenExchangeResponse:
        """
        Exchange a short-lived token for a long-lived token.

        - Facebook Login: ``oauth/access_token`` + ``fb_exchange_token``
        - Instagram Login: ``/access_token`` + ``ig_exchange_token`` (needs app secret)
        """
        token = short_lived_token or self.access_token
        if not token:
            raise InstagramAPIError("No access token provided for exchange")

        auth_mode = self.settings.instagram_auth_mode.value

        if self.settings.is_instagram_login:
            self._require_app_credentials(need_app_id=False)
            data = await self._oauth_get(
                "https://graph.instagram.com/access_token",
                {
                    "grant_type": "ig_exchange_token",
                    "client_secret": self.settings.facebook_app_secret,
                    "access_token": token,
                },
            )
            note = (
                "Instagram Login long-lived tokens last ~60 days. Persist the "
                "returned access_token in INSTAGRAM_ACCESS_TOKEN / your secret store."
            )
        else:
            self._require_app_credentials(need_app_id=True)
            version = self.settings.instagram_api_version
            data = await self._oauth_get(
                f"https://graph.facebook.com/{version}/oauth/access_token",
                {
                    "grant_type": "fb_exchange_token",
                    "client_id": self.settings.facebook_app_id,
                    "client_secret": self.settings.facebook_app_secret,
                    "fb_exchange_token": token,
                },
            )
            note = (
                "Facebook Login long-lived user tokens last ~60 days. Persist the "
                "returned access_token; Page tokens may need a separate Page exchange."
            )

        new_token = data.get("access_token")
        if not new_token:
            raise InstagramAPIError(
                "Token exchange succeeded but no access_token returned"
            )

        applied = False
        if apply_in_memory:
            self._apply_access_token(new_token)
            applied = True

        return TokenExchangeResponse(
            access_token=new_token,
            token_type=data.get("token_type"),
            expires_in=data.get("expires_in"),
            auth_mode=auth_mode,
            applied_in_memory=applied,
            note=note,
        )

    async def refresh_access_token(
        self,
        *,
        access_token: Optional[str] = None,
        apply_in_memory: bool = True,
    ) -> TokenExchangeResponse:
        """
        Refresh a long-lived Instagram Login token (~60 more days).

        Requirements: token is valid, at least 24h old, and not expired.
        Facebook Login has no equivalent refresh endpoint — use
        ``exchange_access_token`` again with a fresh short-lived token instead.
        """
        if self.settings.is_facebook_login:
            raise InstagramAPIError(
                "refresh_access_token is only available for "
                "INSTAGRAM_AUTH_MODE=instagram_login (ig_refresh_token). "
                "For facebook_login, obtain a new short-lived user token and call "
                "exchange_access_token."
            )

        token = access_token or self.access_token
        if not token:
            raise InstagramAPIError("No access token provided for refresh")

        data = await self._oauth_get(
            "https://graph.instagram.com/refresh_access_token",
            {
                "grant_type": "ig_refresh_token",
                "access_token": token,
            },
        )
        new_token = data.get("access_token")
        if not new_token:
            raise InstagramAPIError(
                "Token refresh succeeded but no access_token returned"
            )

        applied = False
        if apply_in_memory:
            self._apply_access_token(new_token)
            applied = True

        return TokenExchangeResponse(
            access_token=new_token,
            token_type=data.get("token_type"),
            expires_in=data.get("expires_in"),
            auth_mode=self.settings.instagram_auth_mode.value,
            applied_in_memory=applied,
            note=(
                "Refreshed Instagram Login long-lived token (~60 days). Token must "
                "have been at least 24h old. Persist access_token outside this process."
            ),
        )

    async def debug_access_token(
        self, *, input_token: Optional[str] = None
    ) -> DebugTokenResponse:
        """
        Inspect token metadata.

        Uses ``GET graph.facebook.com/debug_token`` with an app access token
        (requires FACEBOOK_APP_ID + FACEBOOK_APP_SECRET). Works for tokens from
        the same Meta app. For Instagram Login without app credentials, falls
        back to ``validate_access_token`` (/me) with a limited result.
        """
        token = input_token or self.access_token
        auth_mode = self.settings.instagram_auth_mode.value

        if self.settings.facebook_app_id and self.settings.facebook_app_secret:
            app_token = (
                f"{self.settings.facebook_app_id}|{self.settings.facebook_app_secret}"
            )
            version = self.settings.instagram_api_version
            data = await self._oauth_get(
                f"https://graph.facebook.com/{version}/debug_token",
                {"input_token": token, "access_token": app_token},
            )
            payload = data.get("data") or {}
            return DebugTokenResponse(
                valid=bool(payload.get("is_valid")),
                auth_mode=auth_mode,
                app_id=payload.get("app_id"),
                application=payload.get("application"),
                user_id=payload.get("user_id"),
                scopes=payload.get("scopes"),
                expires_at=payload.get("expires_at"),
                data_access_expires_at=payload.get("data_access_expires_at"),
                issued_at=payload.get("issued_at"),
                type=payload.get("type"),
                error=payload.get("error"),
                raw=payload,
                note="Inspected via graph.facebook.com/debug_token (app token).",
            )

        # Fallback: lightweight /me check (no expiry/scopes without app secret).
        status = await self.validate_access_token()
        return DebugTokenResponse(
            valid=bool(status.get("valid")),
            auth_mode=auth_mode,
            user_id=status.get("user_id") or status.get("id"),
            note=(
                "Limited debug: set FACEBOOK_APP_ID and FACEBOOK_APP_SECRET to use "
                "debug_token (scopes, expires_at). Fell back to GET /me validation."
            ),
            raw=status,
        )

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
