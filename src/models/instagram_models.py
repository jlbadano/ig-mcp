"""
Pydantic models for Instagram API data structures.
"""

import re
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

# Meta Graph timestamps often use "+0000" / "+HHMM"; Python 3.10 fromisoformat
# only accepts "+00:00". Normalize before parsing.
_GRAPH_TZ_OFFSET_RE = re.compile(r"([+-]\d{2})(\d{2})$")


def parse_graph_datetime(value: Union[str, datetime]) -> datetime:
    """Parse a Graph API datetime string for Python 3.10+ compatibility."""
    if isinstance(value, datetime):
        return value
    normalized = value.replace("Z", "+00:00")
    normalized = _GRAPH_TZ_OFFSET_RE.sub(r"\1:\2", normalized)
    return datetime.fromisoformat(normalized)


class MediaType(str, Enum):
    """Instagram media types (published object media_type field)."""

    IMAGE = "IMAGE"
    VIDEO = "VIDEO"
    CAROUSEL_ALBUM = "CAROUSEL_ALBUM"


class ContainerMediaType(str, Enum):
    """media_type values accepted when creating publish containers."""

    IMAGE = "IMAGE"
    VIDEO = "VIDEO"
    REELS = "REELS"
    STORIES = "STORIES"
    CAROUSEL = "CAROUSEL"


class CarouselItemType(str, Enum):
    """Carousel child item types."""

    IMAGE = "IMAGE"
    VIDEO = "VIDEO"


class ContainerStatusCode(str, Enum):
    """Media container status_code values from the Graph API."""

    EXPIRED = "EXPIRED"
    ERROR = "ERROR"
    FINISHED = "FINISHED"
    IN_PROGRESS = "IN_PROGRESS"
    PUBLISHED = "PUBLISHED"


class InsightMetric(str, Enum):
    """Available insight metrics.

    Media metrics follow the Instagram Graph API v27 reference for
    ``GET /{ig-media-id}/insights``. Applicability by media type — FEED
    (image/video/carousel post), REELS, STORY — is annotated per metric.
    Metrics that a given media type does not support cause the API to reject
    the whole request with error #100; ``InstagramClient.get_media_insights``
    drops them and retries with the remaining ones until the request is
    accepted.
    """

    # Core engagement
    IMPRESSIONS = (
        "impressions"  # FEED/STORY; deprecated for media created after 2024-07-02
    )
    REACH = "reach"  # FEED, REELS, STORY (estimated)
    LIKES = "likes"  # FEED, REELS
    COMMENTS = "comments"  # FEED, REELS
    SHARES = "shares"  # FEED, REELS, STORY
    SAVED = "saved"  # FEED, REELS
    VIEWS = "views"  # FEED, REELS, STORY; replaces the removed "video_views"
    # Alias kept for Python callers; Graph API no longer accepts the "video_views" name.
    VIDEO_VIEWS = "views"
    TOTAL_INTERACTIONS = "total_interactions"  # FEED, REELS, STORY (in development)
    REPOSTS = "reposts"  # FEED, REELS, STORY
    REPLIES = "replies"  # STORY (IG Comments; regional zeros possible)
    NAVIGATION = "navigation"  # STORY; optional breakdown=story_navigation_action_type

    # Profile / follows
    PROFILE_VISITS = "profile_visits"  # FEED, STORY
    PROFILE_ACTIVITY = "profile_activity"  # FEED, STORY
    FOLLOWS = "follows"  # FEED, STORY

    # Reels only
    IG_REELS_AVG_WATCH_TIME = "ig_reels_avg_watch_time"
    IG_REELS_VIDEO_VIEW_TOTAL_TIME = "ig_reels_video_view_total_time"  # in development
    REELS_SKIP_RATE = "reels_skip_rate"  # estimated, in development
    CROSSPOSTED_VIEWS = "crossposted_views"  # throws if not shared to Facebook

    # Crosspost / aggregated
    FACEBOOK_VIEWS = (
        "facebook_views"  # FEED, REELS, STORY; throws if not shared to Facebook
    )
    TOTAL_LIKES = "total_likes"  # documented as Facebook Login only (accepted on Unified Login, v27)
    TOTAL_COMMENTS = "total_comments"  # documented as Facebook Login only (accepted on Unified Login, v27)
    TOTAL_VIEWS = "total_views"  # documented as Facebook Login only (accepted on Unified Login, v27)

    # Account-level metric kept for backward compatibility (not valid for media)
    WEBSITE_CLICKS = "website_clicks"


class InsightPeriod(str, Enum):
    """Insight time periods."""

    DAY = "day"
    WEEK = "week"
    DAYS_28 = "days_28"
    LIFETIME = "lifetime"


class MediaInsight(BaseModel):
    """Media insight data - supports both value list and total_value formats.

    The Graph API returns an empty data set instead of ``0`` for metrics without
    data, so ``values`` is optional; breakdown-style metrics also return
    ``total_value``.
    """

    name: str
    period: str
    values: Optional[List[Dict[str, Any]]] = None
    total_value: Optional[Dict[str, Any]] = None
    title: str
    description: str
    id: Optional[str] = None


class AccountInsight(BaseModel):
    """Account insight data - supports both time series and total value formats."""

    name: str
    period: str
    values: Optional[List[Dict[str, Any]]] = None
    total_value: Optional[Dict[str, Any]] = None
    title: Optional[str] = None
    description: Optional[str] = None
    id: Optional[str] = None


class RateLimitInfo(BaseModel):
    """Rate limit information."""

    app_id: str
    call_count: int
    total_cputime: int
    total_time: int


class InstagramProfile(BaseModel):
    """Instagram business profile information."""

    id: str
    username: str
    name: Optional[str] = None
    biography: Optional[str] = None
    website: Optional[str] = None
    followers_count: Optional[int] = None
    follows_count: Optional[int] = None
    media_count: Optional[int] = None
    profile_picture_url: Optional[str] = None


class InstagramMedia(BaseModel):
    """Instagram media post."""

    id: str
    media_type: MediaType
    media_url: Optional[str] = None
    permalink: Optional[str] = None
    thumbnail_url: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[datetime] = None
    like_count: Optional[int] = None
    comments_count: Optional[int] = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        """Parse timestamp from ISO string."""
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class UserTag(BaseModel):
    """User tag for media."""

    username: str
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)


def _validate_caption_length(v: Optional[str]) -> Optional[str]:
    """Shared caption length check (Instagram 2200 char limit)."""
    if v and len(v) > 2200:
        raise ValueError("Caption must be 2200 characters or less")
    return v


class PublishMediaRequest(BaseModel):
    """Request to publish a feed photo (or legacy video→Reel) to Instagram."""

    image_url: Optional[HttpUrl] = None
    video_url: Optional[HttpUrl] = None
    caption: Optional[str] = None
    location_id: Optional[str] = None
    user_tags: Optional[List[UserTag]] = None
    alt_text: Optional[str] = None

    @field_validator("caption")
    @classmethod
    def validate_caption_length(cls, v):
        """Validate caption length."""
        return _validate_caption_length(v)

    @field_validator("alt_text")
    @classmethod
    def validate_alt_text_length(cls, v):
        """Validate alt text length."""
        if v and len(v) > 1000:
            raise ValueError("alt_text must be 1000 characters or less")
        return v

    @model_validator(mode="after")
    def require_media_url(self):
        """Require exactly one of image_url or video_url."""
        if bool(self.image_url) == bool(self.video_url):
            raise ValueError("Provide exactly one of image_url or video_url")
        return self


class PublishReelRequest(BaseModel):
    """Request to publish an Instagram Reel."""

    video_url: HttpUrl
    caption: Optional[str] = None
    cover_url: Optional[HttpUrl] = None
    share_to_feed: bool = True
    thumb_offset: Optional[int] = None
    location_id: Optional[str] = None
    wait_for_processing: bool = True

    @field_validator("caption")
    @classmethod
    def validate_caption_length(cls, v):
        return _validate_caption_length(v)


class PublishStoryRequest(BaseModel):
    """Request to publish an Instagram Story (24h)."""

    image_url: Optional[HttpUrl] = None
    video_url: Optional[HttpUrl] = None
    wait_for_processing: bool = True

    @model_validator(mode="after")
    def require_media_url(self):
        """Require exactly one of image_url or video_url."""
        if bool(self.image_url) == bool(self.video_url):
            raise ValueError("Provide exactly one of image_url or video_url")
        return self


class CarouselItem(BaseModel):
    """One child item in a carousel album."""

    type: CarouselItemType
    url: HttpUrl
    alt_text: Optional[str] = None

    @field_validator("alt_text")
    @classmethod
    def validate_alt_text_length(cls, v):
        if v and len(v) > 1000:
            raise ValueError("alt_text must be 1000 characters or less")
        return v


class PublishCarouselRequest(BaseModel):
    """Request to publish a carousel (2–10 images/videos)."""

    items: List[CarouselItem] = Field(..., min_length=2, max_length=10)
    caption: Optional[str] = None
    location_id: Optional[str] = None
    wait_for_processing: bool = True

    @field_validator("caption")
    @classmethod
    def validate_caption_length(cls, v):
        return _validate_caption_length(v)


class PublishMediaResponse(BaseModel):
    """Response from publishing media."""

    id: str
    status: str = "published"
    container_id: Optional[str] = None
    media_product_type: Optional[str] = None


class ContainerStatus(BaseModel):
    """Media container processing status."""

    id: str
    status_code: Optional[str] = None
    status: Optional[str] = None


class InstagramError(BaseModel):
    """Instagram API error response."""

    message: str
    type: Optional[str] = None
    code: Optional[int] = None
    error_subcode: Optional[int] = None
    fbtrace_id: Optional[str] = None


class FacebookPage(BaseModel):
    """Facebook page information."""

    id: str
    name: str
    access_token: Optional[str] = None
    category: Optional[str] = None
    instagram_business_account: Optional[Dict[str, str]] = None


class AccountInsights(BaseModel):
    """Instagram account insights."""

    model_config = ConfigDict(extra="allow")

    impressions: Optional[int] = None
    reach: Optional[int] = None
    profile_views: Optional[int] = None
    website_clicks: Optional[int] = None
    follower_count: Optional[int] = None
    email_contacts: Optional[int] = None
    phone_call_clicks: Optional[int] = None
    text_message_clicks: Optional[int] = None
    get_directions_clicks: Optional[int] = None


class GetInsightsRequest(BaseModel):
    """Request model for getting insights."""

    media_id: str = Field(..., description="Media ID to get insights for")
    metrics: List[InsightMetric] = Field(..., description="Metrics to retrieve")
    period: Optional[InsightPeriod] = Field(
        InsightPeriod.LIFETIME, description="Time period"
    )


class ErrorResponse(BaseModel):
    """Error response model."""

    error: Dict[str, Any] = Field(..., description="Error details")

    @property
    def message(self) -> str:
        """Get error message."""
        return self.error.get("message", "Unknown error")

    @property
    def code(self) -> int:
        """Get error code."""
        return self.error.get("code", 0)

    @property
    def error_subcode(self) -> Optional[int]:
        """Get error subcode."""
        return self.error.get("error_subcode")


class MCPToolResult(BaseModel):
    """MCP tool execution result."""

    success: bool = Field(..., description="Whether the operation was successful")
    data: Optional[Dict[str, Any]] = Field(None, description="Result data")
    error: Optional[str] = Field(None, description="Error message if failed")
    metadata: Optional[Dict[str, Any]] = Field(None, description="Additional metadata")


class CacheEntry(BaseModel):
    """Cache entry model."""

    key: str = Field(..., description="Cache key")
    value: Dict[str, Any] = Field(..., description="Cached value")
    expires_at: datetime = Field(..., description="Expiration timestamp")
    created_at: datetime = Field(
        default_factory=datetime.utcnow, description="Creation timestamp"
    )

    @property
    def is_expired(self) -> bool:
        """Check if cache entry is expired."""
        return datetime.utcnow() > self.expires_at


class InstagramMessage(BaseModel):
    """Instagram direct message."""

    id: str
    from_id: str = Field(..., alias="from")
    to: List[Dict[str, str]]
    message: Optional[str] = None
    created_time: datetime
    attachments: Optional[List[Dict[str, Any]]] = None

    model_config = ConfigDict(populate_by_name=True)

    @field_validator("created_time", mode="before")
    @classmethod
    def parse_created_time(cls, v):
        """Parse timestamp from ISO string."""
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class InstagramConversation(BaseModel):
    """Instagram DM conversation."""

    id: str
    updated_time: datetime
    messages: Optional[List[InstagramMessage]] = None
    participants: Optional[List[Dict[str, str]]] = None
    message_count: Optional[int] = None

    @field_validator("updated_time", mode="before")
    @classmethod
    def parse_updated_time(cls, v):
        """Parse timestamp from ISO string."""
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class SendDMRequest(BaseModel):
    """Request to send Instagram DM."""

    recipient_id: str = Field(
        ..., description="Instagram Scoped User ID (IGSID) of recipient"
    )
    message: str = Field(..., description="Message text to send")
    message_type: str = Field(
        default="text", description="Message type (text, image, template)"
    )

    @field_validator("message")
    @classmethod
    def validate_message_length(cls, v):
        """Validate message length."""
        if len(v) > 1000:
            raise ValueError("Message must be 1000 characters or less")
        return v


class SendDMResponse(BaseModel):
    """Response from sending Instagram DM."""

    message_id: str
    recipient_id: str
    success: bool = True


class InstagramCommentFrom(BaseModel):
    """Author of an Instagram comment (IGSID + username when available)."""

    id: Optional[str] = None
    username: Optional[str] = None


class InstagramComment(BaseModel):
    """Instagram media comment (IG Comment)."""

    id: str
    text: Optional[str] = None
    timestamp: Optional[datetime] = None
    username: Optional[str] = None
    like_count: Optional[int] = None
    hidden: Optional[bool] = None
    parent_id: Optional[str] = None
    from_: Optional[InstagramCommentFrom] = Field(None, alias="from")
    media: Optional[Dict[str, Any]] = None
    replies: Optional[List["InstagramComment"]] = None

    model_config = ConfigDict(populate_by_name=True)

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        """Parse Graph API timestamp."""
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v

    @field_validator("replies", mode="before")
    @classmethod
    def unwrap_replies_edge(cls, v):
        """Accept either a list or Graph ``{"data": [...]}`` edge."""
        if isinstance(v, dict) and "data" in v:
            return v.get("data") or []
        return v


class ReplyToCommentRequest(BaseModel):
    """Request to reply to an Instagram comment."""

    comment_id: str = Field(..., description="Parent IG Comment ID")
    message: str = Field(..., description="Reply text")

    @field_validator("message")
    @classmethod
    def validate_message(cls, v: str) -> str:
        text = (v or "").strip()
        if not text:
            raise ValueError("Reply message must not be empty")
        if len(text) > 2200:
            raise ValueError("Reply message must be 2200 characters or less")
        return text


class ReplyToCommentResponse(BaseModel):
    """Response from creating a comment reply."""

    id: str
    parent_id: Optional[str] = None


class HideCommentResponse(BaseModel):
    """Response from hide/unhide comment."""

    success: bool
    comment_id: str
    hidden: bool


class DeleteCommentResponse(BaseModel):
    """Response from deleting a comment."""

    success: bool
    comment_id: str


class SetMediaCommentsEnabledResponse(BaseModel):
    """Response from enabling/disabling comments on media."""

    success: bool
    media_id: str
    comment_enabled: bool


InstagramComment.model_rebuild()


class TokenExchangeResponse(BaseModel):
    """Result of exchanging or refreshing an access token."""

    access_token: str
    token_type: Optional[str] = None
    expires_in: Optional[int] = None
    auth_mode: str
    applied_in_memory: bool = False
    note: Optional[str] = None


class DebugTokenResponse(BaseModel):
    """Result of inspecting an access token."""

    valid: bool
    auth_mode: str
    app_id: Optional[str] = None
    application: Optional[str] = None
    user_id: Optional[str] = None
    scopes: Optional[List[str]] = None
    expires_at: Optional[int] = None
    data_access_expires_at: Optional[int] = None
    issued_at: Optional[int] = None
    type: Optional[str] = None
    error: Optional[Dict[str, Any]] = None
    raw: Optional[Dict[str, Any]] = None
    note: Optional[str] = None


class HashtagSearchResult(BaseModel):
    """Result of resolving a hashtag name to an IG Hashtag ID."""

    id: str
    name: str
    note: Optional[str] = None


class HashtagMedia(BaseModel):
    """Public media returned by hashtag recent/top edges (Facebook Login)."""

    id: str
    media_type: Optional[str] = None
    media_url: Optional[str] = None
    permalink: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[datetime] = None
    like_count: Optional[int] = None
    comments_count: Optional[int] = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class ContentPublishingLimit(BaseModel):
    """IG User content publishing quota usage (rolling window)."""

    quota_usage: int
    quota_total: Optional[int] = None
    quota_duration: Optional[int] = None
    note: Optional[str] = None


class StoryMedia(BaseModel):
    """Live story IG Media from GET /{ig-user-id}/stories (Facebook Login)."""

    id: str
    media_type: Optional[str] = None
    media_product_type: Optional[str] = None
    media_url: Optional[str] = None
    permalink: Optional[str] = None
    thumbnail_url: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[datetime] = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class TaggedMedia(BaseModel):
    """Media where the authenticated IG User was photo-tagged (/{id}/tags)."""

    id: str
    username: Optional[str] = None
    media_type: Optional[str] = None
    media_url: Optional[str] = None
    permalink: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[datetime] = None
    like_count: Optional[int] = None
    comments_count: Optional[int] = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class BusinessDiscoveryMedia(BaseModel):
    """Public media nested under business_discovery field expansion."""

    id: str
    caption: Optional[str] = None
    media_type: Optional[str] = None
    media_url: Optional[str] = None
    permalink: Optional[str] = None
    timestamp: Optional[datetime] = None
    like_count: Optional[int] = None
    comments_count: Optional[int] = None
    # Business Discovery documents view_count on nested media (not the media insights views metric).
    view_count: Optional[int] = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        if isinstance(v, str):
            return parse_graph_datetime(v)
        return v


class BusinessDiscoveryResult(BaseModel):
    """Public profile (+ optional media) for another Business/Creator account."""

    id: str
    username: Optional[str] = None
    name: Optional[str] = None
    biography: Optional[str] = None
    website: Optional[str] = None
    profile_picture_url: Optional[str] = None
    followers_count: Optional[int] = None
    media_count: Optional[int] = None
    media: Optional[List[BusinessDiscoveryMedia]] = None
    media_paging: Optional[Dict[str, Any]] = None
    queried_by_account_id: Optional[str] = None
    note: Optional[str] = None
