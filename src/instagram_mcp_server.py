#!/usr/bin/env python3
"""
Instagram MCP Server - A Model Context Protocol server for Instagram API integration.

This server provides tools, resources, and prompts for interacting with Instagram's Graph API,
enabling AI applications to manage Instagram business accounts programmatically.
"""

import asyncio
import json
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import structlog
from mcp.server import Server
from mcp.server.lowlevel.server import NotificationOptions
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.types import Prompt, Resource, TextContent, Tool

from .config import get_settings
from .instagram_client import InstagramAPIError, InstagramClient
from .models.instagram_models import (
    InsightMetric,
    InsightPeriod,
    MCPToolResult,
    PublishCarouselRequest,
    PublishMediaRequest,
    PublishReelRequest,
    PublishStoryRequest,
    ReplyToCommentRequest,
)

# Configure logging
logger = structlog.get_logger(__name__)

# Metric names exposed by the get_media_insights tool. Derived from InsightMetric
# so the JSON schema never drifts from the enum; account-level metrics excluded.
ACCOUNT_ONLY_INSIGHT_METRICS = frozenset({InsightMetric.WEBSITE_CLICKS})
MEDIA_INSIGHT_METRIC_NAMES: List[str] = [
    m.value for m in InsightMetric if m not in ACCOUNT_ONLY_INSIGHT_METRICS
]

# Global Instagram client
instagram_client: Optional[InstagramClient] = None


class InstagramMCPServer:
    """Instagram MCP Server implementation."""

    def __init__(self):
        self.settings = get_settings()
        self.server = Server(self.settings.mcp_server_name)
        self._setup_handlers()

    def _setup_handlers(self):
        """Set up MCP server handlers."""

        # Tools
        @self.server.list_tools()
        async def handle_list_tools() -> List[Tool]:
            """List available tools."""
            return [
                Tool(
                    name="get_profile_info",
                    description=(
                        "Get Instagram business profile information including "
                        "followers, bio, and account details"
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": (
                                    "Instagram business account ID (optional, "
                                    "uses configured account if not provided)"
                                ),
                            }
                        },
                    },
                ),
                Tool(
                    name="get_media_posts",
                    description=(
                        "Get recent media posts from Instagram account "
                        "with engagement metrics"
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": "Instagram business account ID (optional)",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Number of posts to retrieve (max 100)",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 25,
                            },
                            "after": {
                                "type": "string",
                                "description": (
                                    "Pagination cursor for getting posts "
                                    "after a specific point"
                                ),
                            },
                        },
                    },
                ),
                Tool(
                    name="get_media_insights",
                    description=(
                        "Get detailed insights and analytics for a specific Instagram "
                        "media object (feed, Reel, or live Story by media_id). For "
                        "Story defaults prefer get_story_insights."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "media_id": {
                                "type": "string",
                                "description": "Instagram media ID to get insights for",
                            },
                            "metrics": {
                                "type": "array",
                                "items": {
                                    "type": "string",
                                    "enum": MEDIA_INSIGHT_METRIC_NAMES,
                                },
                                "description": (
                                    "Specific metrics to retrieve (optional; defaults "
                                    "to reach, likes, comments, shares, saved, views). "
                                    "Graph API v27 media metrics - reach, likes, "
                                    "comments, shares, saved, views, total_interactions, "
                                    "reposts, profile_visits, profile_activity, follows; "
                                    "Story: replies, navigation; "
                                    "reels-only: ig_reels_avg_watch_time, "
                                    "ig_reels_video_view_total_time, reels_skip_rate, "
                                    "crossposted_views; facebook_views (throws if not "
                                    "shared to Facebook); total_likes, total_comments, "
                                    "total_views (documented as Facebook Login "
                                    "only); impressions is "
                                    "deprecated for media created after 2024-07-02. "
                                    "Metrics rejected for the given media type are "
                                    "dropped and the request is retried with the rest."
                                ),
                            },
                        },
                        "required": ["media_id"],
                    },
                ),
                Tool(
                    name="publish_media",
                    description=(
                        "Publish a feed photo, or a video as a Reel shared to feed. "
                        "For Reels-specific options use publish_reel; for Stories use "
                        "publish_story; for albums use publish_carousel. "
                        "Images are aspect-ratio validated before upload."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "image_url": {
                                "type": "string",
                                "format": "uri",
                                "description": (
                                    "Public HTTPS URL of the image (JPEG preferred). "
                                    "Required unless video_url is given."
                                ),
                            },
                            "video_url": {
                                "type": "string",
                                "format": "uri",
                                "description": (
                                    "Public HTTPS URL of the video (published as "
                                    "REELS with share_to_feed). Required unless "
                                    "image_url is given."
                                ),
                            },
                            "caption": {
                                "type": "string",
                                "description": "Caption for the post (optional, max 2200)",
                            },
                            "location_id": {
                                "type": "string",
                                "description": (
                                    "Facebook location ID for geotagging (optional)"
                                ),
                            },
                            "alt_text": {
                                "type": "string",
                                "description": "Alt text for image accessibility (optional)",
                            },
                        },
                    },
                ),
                Tool(
                    name="publish_reel",
                    description=(
                        "Publish an Instagram Reel (short video). Waits for video "
                        "processing by default before media_publish."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "video_url": {
                                "type": "string",
                                "format": "uri",
                                "description": "Public HTTPS URL of the video",
                            },
                            "caption": {
                                "type": "string",
                                "description": "Reel caption (optional, max 2200)",
                            },
                            "cover_url": {
                                "type": "string",
                                "format": "uri",
                                "description": "Optional custom cover image HTTPS URL",
                            },
                            "share_to_feed": {
                                "type": "boolean",
                                "default": True,
                                "description": "Also share the Reel to the main feed",
                            },
                            "thumb_offset": {
                                "type": "integer",
                                "description": "Thumbnail offset in milliseconds (optional)",
                            },
                            "location_id": {
                                "type": "string",
                                "description": "Location ID for geotagging (optional)",
                            },
                            "wait_for_processing": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "Poll container status until FINISHED before publish"
                                ),
                            },
                        },
                        "required": ["video_url"],
                    },
                ),
                Tool(
                    name="publish_story",
                    description=(
                        "Publish an Instagram Story (image or video). Stories expire "
                        "after about 24 hours."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "image_url": {
                                "type": "string",
                                "format": "uri",
                                "description": "Public HTTPS URL of a story image",
                            },
                            "video_url": {
                                "type": "string",
                                "format": "uri",
                                "description": "Public HTTPS URL of a story video",
                            },
                            "wait_for_processing": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "Poll container status until FINISHED before publish"
                                ),
                            },
                        },
                    },
                ),
                Tool(
                    name="publish_carousel",
                    description=(
                        "Publish a carousel/album (2–10 images and/or videos). "
                        "Creates child containers, a CAROUSEL parent, then publishes."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "items": {
                                "type": "array",
                                "minItems": 2,
                                "maxItems": 10,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "type": {
                                            "type": "string",
                                            "enum": ["IMAGE", "VIDEO"],
                                        },
                                        "url": {
                                            "type": "string",
                                            "format": "uri",
                                            "description": "Public HTTPS media URL",
                                        },
                                        "alt_text": {
                                            "type": "string",
                                            "description": "Alt text for IMAGE items",
                                        },
                                    },
                                    "required": ["type", "url"],
                                },
                                "description": "Carousel children (2–10)",
                            },
                            "caption": {
                                "type": "string",
                                "description": "Caption for the carousel (optional)",
                            },
                            "location_id": {
                                "type": "string",
                                "description": "Location ID for geotagging (optional)",
                            },
                            "wait_for_processing": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "Poll child/parent containers before publish"
                                ),
                            },
                        },
                        "required": ["items"],
                    },
                ),
                Tool(
                    name="get_container_status",
                    description=(
                        "Check Instagram media container processing status "
                        "(status_code: IN_PROGRESS, FINISHED, ERROR, EXPIRED, "
                        "PUBLISHED). Useful when publishing videos/reels without "
                        "wait_for_processing."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "container_id": {
                                "type": "string",
                                "description": (
                                    "Media container ID from a create-container call"
                                ),
                            }
                        },
                        "required": ["container_id"],
                    },
                ),
                Tool(
                    name="get_media_comments",
                    description=(
                        "List comments on an Instagram media post. Requires "
                        "instagram_manage_comments (Facebook Login) or "
                        "instagram_business_manage_comments (Instagram Login)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "media_id": {
                                "type": "string",
                                "description": "Instagram media ID",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Number of comments to retrieve (max 100)",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 25,
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                        "required": ["media_id"],
                    },
                ),
                Tool(
                    name="get_comment",
                    description=(
                        "Get a single Instagram comment by ID, optionally including "
                        "nested replies. Requires comment management permission."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "comment_id": {
                                "type": "string",
                                "description": "Instagram comment ID",
                            },
                            "include_replies": {
                                "type": "boolean",
                                "default": False,
                                "description": "Include replies edge when true",
                            },
                        },
                        "required": ["comment_id"],
                    },
                ),
                Tool(
                    name="get_comment_replies",
                    description=(
                        "List replies under an Instagram comment. Requires comment "
                        "management permission."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "comment_id": {
                                "type": "string",
                                "description": "Parent Instagram comment ID",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Number of replies to retrieve (max 100)",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 25,
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                        "required": ["comment_id"],
                    },
                ),
                Tool(
                    name="reply_to_comment",
                    description=(
                        "Reply publicly to an Instagram comment. Requires "
                        "instagram_manage_comments / instagram_business_manage_comments."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "comment_id": {
                                "type": "string",
                                "description": "Parent Instagram comment ID",
                            },
                            "message": {
                                "type": "string",
                                "description": "Reply text (max 2200 characters)",
                            },
                        },
                        "required": ["comment_id", "message"],
                    },
                ),
                Tool(
                    name="hide_comment",
                    description=(
                        "Hide or unhide an Instagram comment (media owner only). "
                        "Hidden comments are removed from public view but not deleted."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "comment_id": {
                                "type": "string",
                                "description": "Instagram comment ID",
                            },
                            "hide": {
                                "type": "boolean",
                                "default": True,
                                "description": "True to hide, false to unhide",
                            },
                        },
                        "required": ["comment_id"],
                    },
                ),
                Tool(
                    name="delete_comment",
                    description=(
                        "Permanently delete an Instagram comment (media owner only). "
                        "Irreversible. Live-video comments cannot be deleted via API."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "comment_id": {
                                "type": "string",
                                "description": "Instagram comment ID to delete",
                            }
                        },
                        "required": ["comment_id"],
                    },
                ),
                Tool(
                    name="set_media_comments_enabled",
                    description=(
                        "Enable or disable comments on an Instagram media post "
                        "(comment_enabled). Requires comment management permission."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "media_id": {
                                "type": "string",
                                "description": "Instagram media ID",
                            },
                            "comment_enabled": {
                                "type": "boolean",
                                "description": "True to allow comments, false to disable",
                            },
                        },
                        "required": ["media_id", "comment_enabled"],
                    },
                ),
                Tool(
                    name="get_account_pages",
                    description=(
                        "Get Facebook pages connected to the account and "
                        "their Instagram business accounts. "
                        "Only available with INSTAGRAM_AUTH_MODE=facebook_login "
                        "(Page-linked). Not supported for Instagram Login."
                    ),
                    inputSchema={"type": "object", "properties": {}},
                ),
                Tool(
                    name="search_hashtag",
                    description=(
                        "Resolve an Instagram hashtag name to its global hashtag ID "
                        "(ig_hashtag_search). Facebook Login only — not available with "
                        "Instagram Login. Requires Instagram Public Content Access. "
                        "Limited to ~30 unique hashtag queries per 7 days."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Hashtag name with or without leading #",
                            },
                            "account_id": {
                                "type": "string",
                                "description": (
                                    "IG User ID performing the query (optional)"
                                ),
                            },
                        },
                        "required": ["query"],
                    },
                ),
                Tool(
                    name="get_hashtag_recent_media",
                    description=(
                        "List recent public media for a hashtag (~last 24 hours). "
                        "Facebook Login only. Use search_hashtag first to get hashtag_id."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "hashtag_id": {
                                "type": "string",
                                "description": "IG Hashtag ID from search_hashtag",
                            },
                            "account_id": {
                                "type": "string",
                                "description": "IG User ID (optional)",
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "default": 25,
                                "description": "Max results per page (API max 50)",
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                        "required": ["hashtag_id"],
                    },
                ),
                Tool(
                    name="get_hashtag_top_media",
                    description=(
                        "List top/popular public media for a hashtag. "
                        "Facebook Login only. Use search_hashtag first to get hashtag_id."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "hashtag_id": {
                                "type": "string",
                                "description": "IG Hashtag ID from search_hashtag",
                            },
                            "account_id": {
                                "type": "string",
                                "description": "IG User ID (optional)",
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "default": 25,
                                "description": "Max results per page (API max 50)",
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                        "required": ["hashtag_id"],
                    },
                ),
                Tool(
                    name="get_content_publishing_limit",
                    description=(
                        "Check how many content publishes this IG User has used in the "
                        "rolling quota window (GET /{ig-user-id}/content_publishing_limit). "
                        "Available for Facebook Login and Instagram Login. Call before "
                        "publish bursts; read quota_total from the response."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": "Instagram professional account ID (optional)",
                            },
                            "since": {
                                "type": "integer",
                                "description": (
                                    "Optional Unix timestamp no older than 24 hours "
                                    "to bound quota_usage"
                                ),
                            },
                        },
                    },
                ),
                Tool(
                    name="get_stories",
                    description=(
                        "List live Story IG Media for the authenticated account "
                        "(GET /{ig-user-id}/stories, ~24h window). Facebook Login only. "
                        "Stories are not on the /media edge. Then call get_story_insights "
                        "with a returned media_id."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": "Instagram professional account ID (optional)",
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "default": 25,
                                "description": "Max results per page",
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                    },
                ),
                Tool(
                    name="get_story_insights",
                    description=(
                        "Insights for a live Story media_id (defaults: reach, views, "
                        "replies, shares, navigation). Metrics available ~24h while the "
                        "Story is live; values under 5 may return Graph error #10. Works "
                        "in both auth modes when you already have the media_id "
                        "(get_stories or publish_story)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "media_id": {
                                "type": "string",
                                "description": "Live Story IG Media ID",
                            },
                            "metrics": {
                                "type": "array",
                                "items": {
                                    "type": "string",
                                    "enum": MEDIA_INSIGHT_METRIC_NAMES,
                                },
                                "description": (
                                    "Optional Story-capable metrics override "
                                    "(e.g. reach, views, replies, shares, navigation, "
                                    "follows, profile_visits)"
                                ),
                            },
                        },
                        "required": ["media_id"],
                    },
                ),
                Tool(
                    name="get_tagged_media",
                    description=(
                        "List media where this professional account was photo-tagged "
                        "(GET /{ig-user-id}/tags). Facebook Login only — Instagram Login "
                        "cannot access tagging. This is photo-tags, not caption @mentions."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": "Instagram professional account ID (optional)",
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "default": 25,
                                "description": "Max results per page",
                            },
                            "after": {
                                "type": "string",
                                "description": "Pagination cursor (optional)",
                            },
                        },
                    },
                ),
                Tool(
                    name="business_discovery",
                    description=(
                        "Public profile (and optional media) for another Instagram "
                        "Business or Creator via Meta business_discovery.username(<target>). "
                        "Facebook Login only (instagram_basic, instagram_manage_insights, "
                        "pages_read_engagement). Does not work for personal accounts."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "target_username": {
                                "type": "string",
                                "description": (
                                    "Target Business/Creator username "
                                    "(with or without leading @)"
                                ),
                            },
                            "account_id": {
                                "type": "string",
                                "description": (
                                    "Your IG User ID performing the query (optional)"
                                ),
                            },
                            "include_media": {
                                "type": "boolean",
                                "default": False,
                                "description": (
                                    "If true, expand nested media on the target account"
                                ),
                            },
                            "media_limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "default": 25,
                                "description": "Max nested media items when include_media",
                            },
                            "after": {
                                "type": "string",
                                "description": (
                                    "Pagination cursor for nested media "
                                    "(business_discovery media.after)"
                                ),
                            },
                        },
                        "required": ["target_username"],
                    },
                ),
                Tool(
                    name="get_account_insights",
                    description=(
                        "Get account-level insights and analytics for "
                        "Instagram business account"
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_id": {
                                "type": "string",
                                "description": "Instagram business account ID (optional)",
                            },
                            "metrics": {
                                "type": "array",
                                "items": {
                                    "type": "string",
                                    "enum": [
                                        "reach",
                                        "profile_views",
                                        "website_clicks",
                                        "accounts_engaged",
                                    ],
                                },
                                "description": (
                                    "Specific metrics to retrieve "
                                    "(Note: follower_count is available via "
                                    "get_profile_info)"
                                ),
                            },
                            "period": {
                                "type": "string",
                                "enum": ["day", "lifetime"],
                                "description": (
                                    "Time period for insights (day for "
                                    "engagement metrics, lifetime for "
                                    "demographics)"
                                ),
                                "default": "day",
                            },
                        },
                    },
                ),
                Tool(
                    name="validate_access_token",
                    description=(
                        "Validate the Instagram API access token and return "
                        "auth mode metadata (facebook_login vs instagram_login)"
                    ),
                    inputSchema={"type": "object", "properties": {}},
                ),
                Tool(
                    name="exchange_access_token",
                    description=(
                        "Exchange a short-lived token for a long-lived token. "
                        "Facebook Login: fb_exchange_token (needs APP_ID+SECRET). "
                        "Instagram Login: ig_exchange_token (needs APP_SECRET). "
                        "Returns the new token; optionally applies it in-memory for "
                        "this process (persist to INSTAGRAM_ACCESS_TOKEN yourself)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "short_lived_token": {
                                "type": "string",
                                "description": (
                                    "Short-lived token to exchange (optional; "
                                    "defaults to configured INSTAGRAM_ACCESS_TOKEN)"
                                ),
                            },
                            "apply_in_memory": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "If true, update the running client's token"
                                ),
                            },
                        },
                    },
                ),
                Tool(
                    name="refresh_access_token",
                    description=(
                        "Refresh a long-lived Instagram Login token "
                        "(ig_refresh_token, ~60 more days). Token must be valid and "
                        "at least 24h old. Not available for facebook_login — use "
                        "exchange_access_token instead."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "access_token": {
                                "type": "string",
                                "description": (
                                    "Long-lived token to refresh (optional; defaults "
                                    "to configured token)"
                                ),
                            },
                            "apply_in_memory": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "If true, update the running client's token"
                                ),
                            },
                        },
                    },
                ),
                Tool(
                    name="debug_access_token",
                    description=(
                        "Inspect token metadata (validity, scopes, expiry). Uses "
                        "graph.facebook.com/debug_token when FACEBOOK_APP_ID and "
                        "FACEBOOK_APP_SECRET are set; otherwise falls back to /me."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "input_token": {
                                "type": "string",
                                "description": (
                                    "Token to inspect (optional; defaults to "
                                    "configured INSTAGRAM_ACCESS_TOKEN)"
                                ),
                            }
                        },
                    },
                ),
                Tool(
                    name="get_conversations",
                    description=(
                        "Get Instagram DM conversations. "
                        "Facebook Login: requires instagram_manage_messages and a "
                        "Page. Instagram Login: uses graph.instagram.com "
                        "me/conversations with instagram_business_manage_messages "
                        "(no Page)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "page_id": {
                                "type": "string",
                                "description": (
                                    "Facebook page ID for facebook_login mode "
                                    "(optional, auto-detected). Ignored for "
                                    "instagram_login."
                                ),
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Number of conversations to retrieve (max 100)",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 25,
                            },
                        },
                    },
                ),
                Tool(
                    name="get_conversation_messages",
                    description=(
                        "Get messages from a specific Instagram DM conversation. "
                        "Requires instagram_manage_messages permission. "
                        "Use get_conversations to get conversation IDs."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "conversation_id": {
                                "type": "string",
                                "description": "Instagram conversation ID",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Number of messages to retrieve (max 100)",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 25,
                            },
                        },
                        "required": ["conversation_id"],
                    },
                ),
                Tool(
                    name="send_dm",
                    description=(
                        "Send Instagram direct message to a user. "
                        "IMPORTANT: Requires messaging permission "
                        "(instagram_manage_messages for Facebook Login, "
                        "instagram_business_manage_messages for Instagram Login); "
                        "Advanced Access often required for third-party accounts. "
                        "Can only reply within 24 hours of user's last message. "
                        "Recipient must have initiated conversation first."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "recipient_id": {
                                "type": "string",
                                "description": "Instagram Scoped User ID (IGSID) of recipient",
                            },
                            "message": {
                                "type": "string",
                                "description": "Message text to send (max 1000 characters)",
                                "maxLength": 1000,
                            },
                        },
                        "required": ["recipient_id", "message"],
                    },
                ),
            ]

        @self.server.call_tool()
        async def handle_call_tool(
            name: str, arguments: Dict[str, Any]
        ) -> Sequence[TextContent]:
            """Handle tool calls."""
            global instagram_client

            if not instagram_client:
                instagram_client = InstagramClient()

            try:
                if name == "get_profile_info":
                    account_id = arguments.get("account_id")
                    profile = await instagram_client.get_profile_info(account_id)

                    result = MCPToolResult(
                        success=True,
                        data=profile.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_media_posts":
                    account_id = arguments.get("account_id")
                    limit = arguments.get("limit", 25)
                    after = arguments.get("after")

                    posts = await instagram_client.get_media_posts(
                        account_id, limit, after
                    )

                    result = MCPToolResult(
                        success=True,
                        data={
                            "posts": [post.model_dump(mode="json") for post in posts],
                            "count": len(posts),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_media_insights":
                    media_id = arguments["media_id"]
                    metrics = arguments.get("metrics")

                    if metrics:
                        metrics = [InsightMetric(m) for m in metrics]

                    insights = await instagram_client.get_media_insights(
                        media_id, metrics
                    )

                    result = MCPToolResult(
                        success=True,
                        data={
                            "media_id": media_id,
                            "insights": [
                                insight.model_dump(mode="json") for insight in insights
                            ],
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "publish_media":
                    request = PublishMediaRequest(**arguments)
                    response = await instagram_client.publish_media(request)

                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "publish_reel":
                    request = PublishReelRequest(**arguments)
                    response = await instagram_client.publish_reel(request)

                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "publish_story":
                    request = PublishStoryRequest(**arguments)
                    response = await instagram_client.publish_story(request)

                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "publish_carousel":
                    request = PublishCarouselRequest(**arguments)
                    response = await instagram_client.publish_carousel(request)

                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_container_status":
                    status = await instagram_client.get_container_status(
                        arguments["container_id"]
                    )

                    result = MCPToolResult(
                        success=True,
                        data=status.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_media_comments":
                    comments = await instagram_client.get_media_comments(
                        arguments["media_id"],
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "media_id": arguments["media_id"],
                            "comments": [
                                c.model_dump(mode="json", by_alias=True)
                                for c in comments
                            ],
                            "count": len(comments),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_comment":
                    comment = await instagram_client.get_comment(
                        arguments["comment_id"],
                        include_replies=bool(arguments.get("include_replies", False)),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=comment.model_dump(mode="json", by_alias=True),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_comment_replies":
                    replies = await instagram_client.get_comment_replies(
                        arguments["comment_id"],
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "comment_id": arguments["comment_id"],
                            "replies": [
                                r.model_dump(mode="json", by_alias=True)
                                for r in replies
                            ],
                            "count": len(replies),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "reply_to_comment":
                    request = ReplyToCommentRequest(**arguments)
                    response = await instagram_client.reply_to_comment(request)
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "hide_comment":
                    hide = arguments.get("hide", True)
                    response = await instagram_client.hide_comment(
                        arguments["comment_id"], hide=bool(hide)
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "delete_comment":
                    response = await instagram_client.delete_comment(
                        arguments["comment_id"]
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "set_media_comments_enabled":
                    response = await instagram_client.set_media_comments_enabled(
                        arguments["media_id"],
                        comment_enabled=bool(arguments["comment_enabled"]),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_account_pages":
                    pages = await instagram_client.get_account_pages()

                    result = MCPToolResult(
                        success=True,
                        data={
                            "pages": [page.model_dump(mode="json") for page in pages],
                            "count": len(pages),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "search_hashtag":
                    found = await instagram_client.search_hashtag(
                        arguments["query"],
                        account_id=arguments.get("account_id"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=found.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_hashtag_recent_media":
                    media = await instagram_client.get_hashtag_recent_media(
                        arguments["hashtag_id"],
                        account_id=arguments.get("account_id"),
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "hashtag_id": arguments["hashtag_id"],
                            "media": [m.model_dump(mode="json") for m in media],
                            "count": len(media),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_hashtag_top_media":
                    media = await instagram_client.get_hashtag_top_media(
                        arguments["hashtag_id"],
                        account_id=arguments.get("account_id"),
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "hashtag_id": arguments["hashtag_id"],
                            "media": [m.model_dump(mode="json") for m in media],
                            "count": len(media),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_content_publishing_limit":
                    limit_info = await instagram_client.get_content_publishing_limit(
                        account_id=arguments.get("account_id"),
                        since=arguments.get("since"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=limit_info.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_stories":
                    stories = await instagram_client.get_stories(
                        account_id=arguments.get("account_id"),
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "stories": [s.model_dump(mode="json") for s in stories],
                            "count": len(stories),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_story_insights":
                    metrics = arguments.get("metrics")
                    if metrics:
                        metrics = [InsightMetric(m) for m in metrics]
                    insights = await instagram_client.get_story_insights(
                        arguments["media_id"], metrics
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "media_id": arguments["media_id"],
                            "insights": [
                                insight.model_dump(mode="json") for insight in insights
                            ],
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_tagged_media":
                    tagged = await instagram_client.get_tagged_media(
                        account_id=arguments.get("account_id"),
                        limit=arguments.get("limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data={
                            "media": [m.model_dump(mode="json") for m in tagged],
                            "count": len(tagged),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "business_discovery":
                    discovered = await instagram_client.business_discovery(
                        arguments["target_username"],
                        account_id=arguments.get("account_id"),
                        include_media=arguments.get("include_media", False),
                        media_limit=arguments.get("media_limit", 25),
                        after=arguments.get("after"),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=discovered.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_account_insights":
                    account_id = arguments.get("account_id")
                    metrics = arguments.get("metrics")
                    period = InsightPeriod(arguments.get("period", "day"))

                    insights = await instagram_client.get_account_insights(
                        account_id, metrics, period
                    )

                    result = MCPToolResult(
                        success=True,
                        data={
                            "insights": [
                                insight.model_dump(mode="json") for insight in insights
                            ],
                            "period": period.value,
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "validate_access_token":
                    token_status = await instagram_client.validate_access_token()

                    result = MCPToolResult(
                        success=True,
                        data=token_status,
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "exchange_access_token":
                    response = await instagram_client.exchange_access_token(
                        short_lived_token=arguments.get("short_lived_token"),
                        apply_in_memory=bool(arguments.get("apply_in_memory", True)),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "refresh_access_token":
                    response = await instagram_client.refresh_access_token(
                        access_token=arguments.get("access_token"),
                        apply_in_memory=bool(arguments.get("apply_in_memory", True)),
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "debug_access_token":
                    response = await instagram_client.debug_access_token(
                        input_token=arguments.get("input_token")
                    )
                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "get_conversations":
                    page_id = arguments.get("page_id")
                    limit = arguments.get("limit", 25)

                    conversations = await instagram_client.get_conversations(
                        page_id, limit
                    )

                    result = MCPToolResult(
                        success=True,
                        data={
                            "conversations": [
                                conv.model_dump(mode="json") for conv in conversations
                            ],
                            "count": len(conversations),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                            "note": "Requires instagram_manage_messages permission",
                        },
                    )

                elif name == "get_conversation_messages":
                    conversation_id = arguments["conversation_id"]
                    limit = arguments.get("limit", 25)

                    messages = await instagram_client.get_conversation_messages(
                        conversation_id, limit
                    )

                    result = MCPToolResult(
                        success=True,
                        data={
                            "conversation_id": conversation_id,
                            "messages": [
                                msg.model_dump(mode="json") for msg in messages
                            ],
                            "count": len(messages),
                        },
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                        },
                    )

                elif name == "send_dm":
                    from .models.instagram_models import SendDMRequest

                    request = SendDMRequest(**arguments)
                    response = await instagram_client.send_dm(request)

                    result = MCPToolResult(
                        success=True,
                        data=response.model_dump(mode="json"),
                        metadata={
                            "tool": name,
                            "timestamp": datetime.utcnow().isoformat(),
                            "note": "24-hour response window applies. Requires Advanced Access.",
                        },
                    )

                else:
                    result = MCPToolResult(success=False, error=f"Unknown tool: {name}")

            except InstagramAPIError as e:
                logger.error("Instagram API error", tool=name, error=str(e))
                result = MCPToolResult(
                    success=False,
                    error=f"Instagram API error: {e.message}",
                    metadata={
                        "error_code": e.error_code,
                        "error_subcode": e.error_subcode,
                    },
                )

            except Exception as e:
                logger.error("Tool execution error", tool=name, error=str(e))
                result = MCPToolResult(
                    success=False, error=f"Tool execution failed: {str(e)}"
                )

            return [
                TextContent(
                    type="text",
                    text=json.dumps(result.model_dump(mode="json"), indent=2),
                )
            ]

        # Resources
        @self.server.list_resources()
        async def handle_list_resources() -> List[Resource]:
            """List available resources."""
            return [
                Resource(
                    uri="instagram://profile",
                    name="Instagram Profile",
                    description="Current Instagram business profile information",
                    mimeType="application/json",
                ),
                Resource(
                    uri="instagram://media/recent",
                    name="Recent Media Posts",
                    description="Recent Instagram posts with engagement metrics",
                    mimeType="application/json",
                ),
                Resource(
                    uri="instagram://insights/account",
                    name="Account Insights",
                    description="Account-level analytics and insights",
                    mimeType="application/json",
                ),
                Resource(
                    uri="instagram://pages",
                    name="Connected Pages",
                    description="Facebook pages connected to the account",
                    mimeType="application/json",
                ),
            ]

        @self.server.read_resource()
        async def handle_read_resource(uri: str) -> str:
            """Handle resource reading."""
            global instagram_client

            if not instagram_client:
                instagram_client = InstagramClient()

            try:
                if uri == "instagram://profile":
                    profile = await instagram_client.get_profile_info()
                    return json.dumps(profile.model_dump(mode="json"), indent=2)

                elif uri == "instagram://media/recent":
                    posts = await instagram_client.get_media_posts(limit=10)
                    return json.dumps(
                        [post.model_dump(mode="json") for post in posts], indent=2
                    )

                elif uri == "instagram://insights/account":
                    insights = await instagram_client.get_account_insights()
                    return json.dumps(
                        [insight.model_dump(mode="json") for insight in insights],
                        indent=2,
                    )

                elif uri == "instagram://pages":
                    pages = await instagram_client.get_account_pages()
                    return json.dumps(
                        [page.model_dump(mode="json") for page in pages], indent=2
                    )

                else:
                    raise ValueError(f"Unknown resource URI: {uri}")

            except Exception as e:
                logger.error("Resource read error", uri=uri, error=str(e))
                return json.dumps({"error": str(e)}, indent=2)

        # Prompts
        @self.server.list_prompts()
        async def handle_list_prompts() -> List[Prompt]:
            """List available prompts."""
            return [
                Prompt(
                    name="analyze_engagement",
                    description="Analyze Instagram post engagement and provide insights",
                    arguments=[
                        {
                            "name": "media_id",
                            "description": "Instagram media ID to analyze",
                            "required": True,
                        },
                        {
                            "name": "comparison_period",
                            "description": "Period to compare against (e.g., 'last_week', 'last_month')",
                            "required": False,
                        },
                    ],
                ),
                Prompt(
                    name="content_strategy",
                    description="Generate content strategy recommendations based on account performance",
                    arguments=[
                        {
                            "name": "focus_area",
                            "description": "Area to focus on (e.g., 'engagement', 'reach', 'growth')",
                            "required": False,
                        },
                        {
                            "name": "time_period",
                            "description": "Time period to analyze (e.g., 'week', 'month')",
                            "required": False,
                        },
                    ],
                ),
                Prompt(
                    name="hashtag_analysis",
                    description="Analyze hashtag performance and suggest improvements",
                    arguments=[
                        {
                            "name": "post_count",
                            "description": "Number of recent posts to analyze",
                            "required": False,
                        }
                    ],
                ),
            ]

        @self.server.get_prompt()
        async def handle_get_prompt(name: str, arguments: Dict[str, str]) -> str:
            """Handle prompt requests."""
            global instagram_client

            if not instagram_client:
                instagram_client = InstagramClient()

            try:
                if name == "analyze_engagement":
                    media_id = arguments.get("media_id")
                    if not media_id:
                        return "Error: media_id is required for engagement analysis"

                    # Get media insights
                    insights = await instagram_client.get_media_insights(media_id)

                    prompt = f"""
Analyze the engagement metrics for Instagram post {media_id}:

Insights Data:
{json.dumps([insight.model_dump(mode='json') for insight in insights], indent=2)}

Please provide:
1. Overall engagement performance assessment
2. Key metrics analysis (impressions, reach, likes, comments, shares)
3. Engagement rate calculation and interpretation
4. Recommendations for improving future posts
5. Comparison with typical performance benchmarks
"""
                    return prompt

                elif name == "content_strategy":
                    focus_area = arguments.get("focus_area", "engagement")
                    time_period = arguments.get("time_period", "week")

                    # Get recent posts and account insights
                    posts = await instagram_client.get_media_posts(limit=20)
                    account_insights = await instagram_client.get_account_insights()

                    prompt = f"""
Generate a content strategy for Instagram focusing on {focus_area} over the {time_period}:

Recent Posts Performance:
{json.dumps([post.model_dump(mode='json') for post in posts[:5]], indent=2)}

Account Insights:
{json.dumps([insight.model_dump(mode='json') for insight in account_insights], indent=2)}

Please provide:
1. Content performance analysis
2. Optimal posting times and frequency
3. Content type recommendations (images, videos, carousels)
4. Caption and hashtag strategies
5. Engagement tactics to improve {focus_area}
6. Specific action items for the next {time_period}
"""
                    return prompt

                elif name == "hashtag_analysis":
                    post_count = int(arguments.get("post_count", "10"))

                    # Get recent posts
                    posts = await instagram_client.get_media_posts(limit=post_count)

                    # Extract hashtags from captions
                    hashtags_data = []
                    for post in posts:
                        if post.caption:
                            hashtags = [
                                word
                                for word in post.caption.split()
                                if word.startswith("#")
                            ]
                            hashtags_data.append(
                                {
                                    "post_id": post.id,
                                    "hashtags": hashtags,
                                    "likes": post.like_count,
                                    "comments": post.comments_count,
                                }
                            )

                    prompt = f"""
Analyze hashtag performance for the last {post_count} Instagram posts:

Hashtag Data:
{json.dumps(hashtags_data, indent=2)}

Please provide:
1. Most frequently used hashtags
2. Hashtag performance correlation with engagement
3. Hashtag diversity analysis
4. Recommendations for hashtag optimization
5. Suggested new hashtags to try
6. Hashtag strategy improvements
"""
                    return prompt

                else:
                    return f"Error: Unknown prompt '{name}'"

            except Exception as e:
                logger.error("Prompt generation error", prompt=name, error=str(e))
                return f"Error generating prompt: {str(e)}"

    async def _validate_token_on_startup(self) -> None:
        """Validate Instagram access token before serving traffic."""
        global instagram_client
        instagram_client = InstagramClient()
        try:
            token_status = await instagram_client.validate_access_token()
            if not token_status.get("valid"):
                logger.error("Invalid Instagram access token", status=token_status)
                sys.exit(1)
            logger.info(
                "Instagram access token validated successfully",
                auth_mode=token_status.get("auth_mode"),
            )
        except Exception as e:
            logger.error("Failed to validate access token", error=str(e))
            sys.exit(1)

    async def _run_stdio(self) -> None:
        """Serve MCP over stdio (default for Claude Desktop / local agents)."""
        async with stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    server_name=self.settings.mcp_server_name,
                    server_version=self.settings.mcp_server_version,
                    capabilities=self.server.get_capabilities(
                        notification_options=NotificationOptions(),
                        experimental_capabilities={},
                    ),
                ),
            )

    async def _run_streamable_http(self) -> None:
        """Serve MCP over Streamable HTTP (loopback by default)."""
        import secrets

        import uvicorn
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request
        from starlette.responses import JSONResponse, Response

        host = self.settings.mcp_http_host
        port = self.settings.mcp_http_port
        path = self.settings.mcp_http_path
        auth_token = (self.settings.mcp_http_auth_token or "").strip()

        if self.settings.mcp_http_allow_remote and host not in (
            "127.0.0.1",
            "localhost",
            "::1",
        ):
            # Config validator already requires auth_token for this case.
            logger.warning(
                "streamable_http bound to non-loopback host; "
                "MCP_HTTP_AUTH_TOKEN is required and TLS at a reverse proxy is recommended",
                host=host,
                port=port,
            )
        elif not auth_token:
            logger.warning(
                "streamable_http running without MCP_HTTP_AUTH_TOKEN; "
                "any local client can call Instagram tools. Set a bearer token for defense in depth."
            )

        app = self.server.streamable_http_app(
            streamable_http_path=path,
            host=host,
        )

        if auth_token:
            expected = f"Bearer {auth_token}"

            class SharedSecretAuthMiddleware(BaseHTTPMiddleware):
                async def dispatch(self, request: Request, call_next) -> Response:
                    provided = request.headers.get("authorization", "")
                    authorized = len(provided) == len(
                        expected
                    ) and secrets.compare_digest(provided, expected)
                    if not authorized:
                        return JSONResponse(
                            {"error": "unauthorized"},
                            status_code=401,
                            headers={"WWW-Authenticate": "Bearer"},
                        )
                    return await call_next(request)

            app.add_middleware(SharedSecretAuthMiddleware)

        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level=self.settings.log_level.lower(),
        )
        server = uvicorn.Server(config)
        logger.info(
            "Instagram MCP Streamable HTTP listening",
            url=f"http://{host}:{port}{path}",
            transport="streamable_http",
            auth_required=bool(auth_token),
        )
        await server.serve()

    async def run(self):
        """Run the MCP server (stdio or streamable_http)."""
        transport = self.settings.mcp_transport
        logger.info(
            "Starting Instagram MCP Server",
            version=self.settings.mcp_server_version,
            transport=transport,
        )

        await self._validate_token_on_startup()

        if transport == "streamable_http":
            await self._run_streamable_http()
        else:
            await self._run_stdio()


async def main():
    """Main entry point."""
    # Configure structured logging
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    # Set log level
    import logging

    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level))

    # Create and run server
    server = InstagramMCPServer()
    await server.run()


def cli() -> None:
    """Sync console-script entry point for setuptools / uvx / npm wrapper."""
    asyncio.run(main())


if __name__ == "__main__":
    cli()
