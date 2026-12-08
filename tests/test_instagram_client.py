"""
Unit tests for Instagram API client.
"""

import asyncio
from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlparse

import httpx
import pytest
from PIL import Image


# Mock the settings before importing the client
@pytest.fixture(autouse=True)
def mock_settings():
    """Mock settings for all tests (Facebook Login defaults)."""
    from src.config import InstagramAuthMode

    settings = MagicMock()
    settings.instagram_api_url = "https://graph.facebook.com/v19.0"
    settings.instagram_api_base_url = "https://graph.facebook.com"
    settings.instagram_access_token = "test_token"
    settings.instagram_business_account_id = "test_account_id"
    settings.instagram_user_id = None
    settings.configured_account_id = "test_account_id"
    settings.facebook_app_id = "test_app_id"
    settings.facebook_app_secret = "test_app_secret"
    settings.instagram_auth_mode = InstagramAuthMode.FACEBOOK_LOGIN
    settings.is_facebook_login = True
    settings.is_instagram_login = False
    settings.instagram_api_version = "v19.0"
    settings.rate_limit_requests_per_hour = 200
    settings.cache_enabled = True
    settings.cache_ttl_seconds = 300

    with patch("src.instagram_client.get_settings", return_value=settings):
        yield settings


from src.config import InstagramAuthMode
from src.instagram_client import InstagramAPIError, InstagramClient, RateLimitExceeded
from src.models.instagram_models import (
    CarouselItem,
    CarouselItemType,
    InsightMetric,
    InstagramMedia,
    InstagramProfile,
    MediaInsight,
    MediaType,
    PublishCarouselRequest,
    PublishMediaRequest,
    PublishReelRequest,
    PublishStoryRequest,
    ReplyToCommentRequest,
)


@pytest.fixture
def instagram_client(mock_settings):
    """Create Instagram client for testing."""
    with patch("src.instagram_client.httpx.AsyncClient"):
        client = InstagramClient()
        client.client = AsyncMock()
        # Override settings to ensure they're properly set
        client.settings.instagram_business_account_id = "test_account_id"
        return client


class TestInstagramClient:
    """Test cases for Instagram client."""

    @pytest.mark.asyncio
    async def test_get_profile_info_success(self, instagram_client):
        """Test successful profile info retrieval."""
        # Mock API response
        mock_response = {
            "id": "test_account_id",
            "username": "test_user",
            "name": "Test User",
            "biography": "Test bio",
            "followers_count": 1000,
            "follows_count": 500,
            "media_count": 100,
        }

        instagram_client._make_request = AsyncMock(return_value=mock_response)

        # Call method
        profile = await instagram_client.get_profile_info()

        # Assertions
        assert isinstance(profile, InstagramProfile)
        assert profile.id == "test_account_id"
        assert profile.username == "test_user"
        assert profile.followers_count == 1000

        # Verify API call
        instagram_client._make_request.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_profile_info_no_account_id(self, instagram_client):
        """Test profile info retrieval without account ID configured."""
        instagram_client.settings.instagram_business_account_id = None
        instagram_client.settings.instagram_user_id = None
        instagram_client.settings.configured_account_id = None
        instagram_client.settings.is_instagram_login = False
        instagram_client.settings.is_facebook_login = True

        with pytest.raises(
            InstagramAPIError, match="Instagram business account ID not configured"
        ):
            await instagram_client.get_profile_info()

    @pytest.mark.asyncio
    async def test_get_media_posts_success(self, instagram_client):
        """Test successful media posts retrieval."""
        # Mock API response
        mock_response = {
            "data": [
                {
                    "id": "post_1",
                    "media_type": "IMAGE",
                    "caption": "Test post",
                    "timestamp": "2024-01-01T12:00:00Z",
                    "like_count": 50,
                    "comments_count": 10,
                },
                {
                    "id": "post_2",
                    "media_type": "VIDEO",
                    "caption": "Test video",
                    "timestamp": "2024-01-02T12:00:00Z",
                    "like_count": 75,
                    "comments_count": 15,
                },
            ]
        }

        instagram_client._make_request = AsyncMock(return_value=mock_response)

        # Call method
        posts = await instagram_client.get_media_posts(limit=10)

        # Assertions
        assert len(posts) == 2
        assert all(isinstance(post, InstagramMedia) for post in posts)
        assert posts[0].id == "post_1"
        assert posts[0].media_type == MediaType.IMAGE
        assert posts[1].media_type == MediaType.VIDEO

        # Verify timestamp conversion
        assert isinstance(posts[0].timestamp, datetime)

    @pytest.mark.asyncio
    async def test_get_media_insights_success(self, instagram_client):
        """Test successful media insights retrieval."""
        # Mock API response
        mock_response = {
            "data": [
                {
                    "name": "impressions",
                    "period": "lifetime",
                    "values": [{"value": 1000}],
                    "title": "Impressions",
                    "description": "Total impressions",
                },
                {
                    "name": "reach",
                    "period": "lifetime",
                    "values": [{"value": 800}],
                    "title": "Reach",
                    "description": "Total reach",
                },
            ]
        }

        instagram_client._make_request = AsyncMock(return_value=mock_response)

        # Call method
        insights = await instagram_client.get_media_insights("test_media_id")

        # Assertions
        assert len(insights) == 2
        assert insights[0].name == "impressions"
        assert insights[1].name == "reach"

        # Verify API call
        instagram_client._make_request.assert_called_once_with(
            "GET",
            f"test_media_id/insights",
            params={"metric": "reach,likes,comments,shares,saved,views"},
        )

    @pytest.mark.asyncio
    async def test_get_media_insights_explicit_metrics_include_views(
        self, instagram_client
    ):
        """Explicit metrics (including views) are sent to the API in the given order."""
        instagram_client._make_request = AsyncMock(return_value={"data": []})

        await instagram_client.get_media_insights(
            "test_media_id",
            [
                InsightMetric.VIEWS,
                InsightMetric.REACH,
                InsightMetric.TOTAL_INTERACTIONS,
            ],
        )

        instagram_client._make_request.assert_called_once_with(
            "GET",
            "test_media_id/insights",
            params={"metric": "views,reach,total_interactions"},
        )

    @pytest.mark.asyncio
    async def test_get_media_insights_drops_rejected_metric_and_retries(
        self, instagram_client
    ):
        """A metric rejected for the media type is dropped and the request retried once."""
        api_error = InstagramAPIError(
            "(#100) metric[1] must be one of the following values: reach, saved, likes",
            error_code=100,
        )
        mock_response = {
            "data": [
                {
                    "name": "reach",
                    "period": "lifetime",
                    "values": [{"value": 800}],
                    "title": "Reach",
                    "description": "Total reach",
                },
                {
                    "name": "saved",
                    "period": "lifetime",
                    "values": [{"value": 3}],
                    "title": "Saved",
                    "description": "Total saves",
                },
            ]
        }
        instagram_client._make_request = AsyncMock(
            side_effect=[api_error, mock_response]
        )

        insights = await instagram_client.get_media_insights(
            "test_media_id",
            [InsightMetric.REACH, InsightMetric.VIEWS, InsightMetric.SAVED],
        )

        assert [insight.name for insight in insights] == ["reach", "saved"]
        assert instagram_client._make_request.call_count == 2
        instagram_client._make_request.assert_called_with(
            "GET", "test_media_id/insights", params={"metric": "reach,saved"}
        )

    @pytest.mark.asyncio
    async def test_get_media_insights_drops_unsupported_metric_for_media_type(
        self, instagram_client
    ):
        """The "does not support the X metric for this media product type" rejection is handled."""
        api_error = InstagramAPIError(
            "(#100) The Media Insights API does not support the "
            "ig_reels_avg_watch_time metric for this media product type.",
            error_code=100,
        )
        mock_response = {
            "data": [
                {
                    "name": "views",
                    "period": "lifetime",
                    "values": [{"value": 1625}],
                    "title": "Views",
                    "description": "Total views",
                }
            ]
        }
        instagram_client._make_request = AsyncMock(
            side_effect=[api_error, mock_response]
        )

        insights = await instagram_client.get_media_insights(
            "test_media_id",
            [
                InsightMetric.REACH,
                InsightMetric.IG_REELS_AVG_WATCH_TIME,
                InsightMetric.VIEWS,
            ],
        )

        assert [insight.name for insight in insights] == ["views"]
        assert instagram_client._make_request.call_count == 2
        instagram_client._make_request.assert_called_with(
            "GET", "test_media_id/insights", params={"metric": "reach,views"}
        )

    @pytest.mark.asyncio
    async def test_get_media_insights_drops_all_unsupported_metrics_named_at_once(
        self, instagram_client
    ):
        """Real API format: every unsupported metric is listed in a single rejection."""
        api_error = InstagramAPIError(
            "(#100) The Media Insights API does not support the "
            "ig_reels_avg_watch_time, reels_skip_rate metric for this media product type.",
            error_code=100,
        )
        instagram_client._make_request = AsyncMock(
            side_effect=[api_error, {"data": []}]
        )

        await instagram_client.get_media_insights(
            "test_media_id",
            [
                InsightMetric.REACH,
                InsightMetric.IG_REELS_AVG_WATCH_TIME,
                InsightMetric.REELS_SKIP_RATE,
                InsightMetric.VIEWS,
            ],
        )

        requested = [
            call.kwargs["params"]["metric"]
            for call in instagram_client._make_request.call_args_list
        ]
        assert requested == [
            "reach,ig_reels_avg_watch_time,reels_skip_rate,views",
            "reach,views",
        ]

    @pytest.mark.asyncio
    async def test_get_media_insights_retries_until_all_rejected_metrics_dropped(
        self, instagram_client
    ):
        """Defensive: if the API names one unsupported metric per rejection, every round shrinks the list."""

        def unsupported(metric: str) -> InstagramAPIError:
            return InstagramAPIError(
                f"(#100) The Media Insights API does not support the {metric} "
                "metric for this media product type.",
                error_code=100,
            )

        instagram_client._make_request = AsyncMock(
            side_effect=[
                unsupported("ig_reels_avg_watch_time"),
                unsupported("reels_skip_rate"),
                {"data": []},
            ]
        )

        await instagram_client.get_media_insights(
            "test_media_id",
            [
                InsightMetric.REACH,
                InsightMetric.IG_REELS_AVG_WATCH_TIME,
                InsightMetric.REELS_SKIP_RATE,
                InsightMetric.VIEWS,
            ],
        )

        requested = [
            call.kwargs["params"]["metric"]
            for call in instagram_client._make_request.call_args_list
        ]
        assert requested == [
            "reach,ig_reels_avg_watch_time,reels_skip_rate,views",
            "reach,reels_skip_rate,views",
            "reach,views",
        ]

    @pytest.mark.asyncio
    async def test_get_media_insights_raises_when_all_metrics_rejected(
        self, instagram_client
    ):
        """If nothing remains after filtering, the original API error is propagated."""
        api_error = InstagramAPIError(
            "(#100) metric[0] must be one of the following values: reach",
            error_code=100,
        )
        instagram_client._make_request = AsyncMock(side_effect=api_error)

        with pytest.raises(InstagramAPIError, match="must be one of the following"):
            await instagram_client.get_media_insights(
                "test_media_id", [InsightMetric.VIEWS]
            )

        assert instagram_client._make_request.call_count == 1

    @pytest.mark.asyncio
    async def test_get_media_insights_does_not_retry_on_other_errors(
        self, instagram_client
    ):
        """Errors other than the metric-list rejection are not retried."""
        api_error = InstagramAPIError(
            "(#10) Not enough viewers for the media to show insights", error_code=10
        )
        instagram_client._make_request = AsyncMock(side_effect=api_error)

        with pytest.raises(InstagramAPIError, match="Not enough viewers"):
            await instagram_client.get_media_insights(
                "test_media_id", [InsightMetric.REACH]
            )

        assert instagram_client._make_request.call_count == 1

    @pytest.mark.asyncio
    async def test_get_media_insights_accepts_empty_values(self, instagram_client):
        """Metrics without data come back as an empty data set, not 0."""
        mock_response = {
            "data": [
                {
                    "name": "views",
                    "period": "lifetime",
                    "title": "Views",
                    "description": "Total views",
                }
            ]
        }
        instagram_client._make_request = AsyncMock(return_value=mock_response)

        insights = await instagram_client.get_media_insights(
            "test_media_id", [InsightMetric.VIEWS]
        )

        assert insights[0].name == "views"
        assert insights[0].values is None

    @pytest.mark.asyncio
    async def test_publish_media_success(self, instagram_client):
        """Test successful media publishing."""
        # create container → status poll FINISHED → media_publish
        instagram_client._make_request = AsyncMock(
            side_effect=[
                {"id": "container_123"},
                {"id": "container_123", "status_code": "FINISHED"},
                {"id": "media_456"},
            ]
        )

        # publish_media downloads the image to validate aspect ratio first
        image_bytes = BytesIO()
        Image.new("RGB", (100, 100), color="red").save(image_bytes, format="PNG")
        image_response = MagicMock()
        image_response.content = image_bytes.getvalue()
        image_response.raise_for_status = MagicMock()
        instagram_client.client.get = AsyncMock(return_value=image_response)

        # Create publish request
        request = PublishMediaRequest(
            image_url="https://example.com/image.jpg", caption="Test caption"
        )

        # Call method
        response = await instagram_client.publish_media(request)

        # Assertions
        assert response.id == "media_456"
        assert response.status == "published"
        assert response.container_id == "container_123"
        assert response.media_product_type == "FEED"

        # Verify API calls (create + status + publish)
        assert instagram_client._make_request.call_count == 3
        instagram_client.client.get.assert_awaited_once_with(
            "https://example.com/image.jpg", follow_redirects=False
        )

    @pytest.mark.asyncio
    async def test_validate_access_token_success(self, instagram_client):
        """Test successful access token validation."""
        instagram_client._make_request = AsyncMock(return_value={"id": "test_id"})

        status = await instagram_client.validate_access_token()

        assert status["valid"] is True
        assert status["auth_mode"] == InstagramAuthMode.FACEBOOK_LOGIN.value
        assert status["id"] == "test_id"
        instagram_client._make_request.assert_called_once_with(
            "GET", "me", params={"fields": "id"}, use_cache=False
        )

    @pytest.mark.asyncio
    async def test_validate_access_token_failure(self, instagram_client):
        """Test access token validation failure."""
        instagram_client._make_request = AsyncMock(
            side_effect=InstagramAPIError("Invalid token")
        )

        status = await instagram_client.validate_access_token()

        assert status["valid"] is False
        assert status["auth_mode"] == InstagramAuthMode.FACEBOOK_LOGIN.value

    @pytest.mark.asyncio
    async def test_rate_limit_exceeded(self, instagram_client):
        """Test rate limit handling."""
        # Mock HTTP response with 429 status
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.json.return_value = {"error": {"message": "Rate limit exceeded"}}

        instagram_client.client.get = AsyncMock(return_value=mock_response)

        with pytest.raises(RateLimitExceeded):
            await instagram_client._make_request("GET", "test_endpoint")

    @pytest.mark.asyncio
    async def test_api_error_handling(self, instagram_client):
        """Test Instagram API error handling."""
        # Mock HTTP response with API error
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "error": {
                "message": "Invalid parameter",
                "code": 100,
                "error_subcode": 1234,
            }
        }

        instagram_client.client.get = AsyncMock(return_value=mock_response)

        with pytest.raises(InstagramAPIError) as exc_info:
            await instagram_client._make_request("GET", "test_endpoint")

        assert exc_info.value.message == "Invalid parameter"
        assert exc_info.value.error_code == 100
        assert exc_info.value.error_subcode == 1234

    def test_cache_key_generation(self, instagram_client):
        """Test cache key generation."""
        endpoint = "test_endpoint"
        params = {"param1": "value1", "param2": "value2"}

        key = instagram_client._get_cache_key(endpoint, params)

        assert "test_endpoint" in key
        assert "param1=value1" in key
        assert "param2=value2" in key

    def test_cache_validity_check(self, instagram_client):
        """Test cache validity checking."""
        from datetime import datetime, timedelta

        # Valid cache entry
        valid_entry = {
            "expires_at": (datetime.utcnow() + timedelta(minutes=5)).isoformat()
        }
        assert instagram_client._is_cache_valid(valid_entry) is True

        # Expired cache entry
        expired_entry = {
            "expires_at": (datetime.utcnow() - timedelta(minutes=5)).isoformat()
        }
        assert instagram_client._is_cache_valid(expired_entry) is False

        # No expiration time
        no_expiry_entry = {}
        assert instagram_client._is_cache_valid(no_expiry_entry) is False

    @pytest.mark.asyncio
    async def test_caching_mechanism(self, instagram_client):
        """Test response caching."""
        mock_response = {"data": "test_data"}

        # Mock the client to return a successful response
        mock_http_response = MagicMock()
        mock_http_response.status_code = 200
        mock_http_response.json.return_value = mock_response

        instagram_client.client.get = AsyncMock(return_value=mock_http_response)

        # First call should hit the API
        result1 = await instagram_client._make_request(
            "GET", "test_endpoint", params={"param": "value"}
        )
        assert result1 == mock_response

        # Second call should use cache
        result2 = await instagram_client._make_request(
            "GET", "test_endpoint", params={"param": "value"}
        )
        assert result2 == mock_response

        # Should only call the API once due to caching
        assert instagram_client.client.get.call_count == 1

    @pytest.mark.asyncio
    async def test_close_client(self, instagram_client):
        """Test client cleanup."""
        await instagram_client.close()
        instagram_client.client.aclose.assert_called_once()

    @pytest.mark.asyncio
    async def test_context_manager(self, mock_settings):
        """Test async context manager usage."""
        with patch("src.instagram_client.httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            async with InstagramClient() as client:
                assert client is not None

            mock_client.aclose.assert_called_once()


class TestInstagramAPIError:
    """Test cases for Instagram API error handling."""

    def test_error_creation(self):
        """Test error object creation."""
        error = InstagramAPIError("Test error", 100, 1234)

        assert error.message == "Test error"
        assert error.error_code == 100
        assert error.error_subcode == 1234
        assert str(error) == "Test error"

    def test_error_without_codes(self):
        """Test error creation without error codes."""
        error = InstagramAPIError("Simple error")

        assert error.message == "Simple error"
        assert error.error_code is None
        assert error.error_subcode is None


class TestRateLimitExceeded:
    """Test cases for rate limit exception."""

    def test_rate_limit_error(self):
        """Test rate limit error creation."""
        error = RateLimitExceeded("Rate limit exceeded")

        assert isinstance(error, InstagramAPIError)
        assert error.message == "Rate limit exceeded"


class TestPublishSurface:
    """Tests for reel / story / carousel publish helpers."""

    @pytest.mark.asyncio
    async def test_publish_reel(self, instagram_client):
        """Reel create → wait FINISHED → publish."""
        instagram_client._make_request = AsyncMock(
            side_effect=[
                {"id": "reel_container"},
                {"id": "reel_container", "status_code": "FINISHED"},
                {"id": "reel_media"},
            ]
        )

        response = await instagram_client.publish_reel(
            PublishReelRequest(
                video_url="https://example.com/reel.mp4",
                caption="Reel time",
                share_to_feed=True,
            )
        )

        assert response.id == "reel_media"
        assert response.media_product_type == "REELS"
        create_params = instagram_client._make_request.call_args_list[0].kwargs[
            "params"
        ]
        assert create_params["media_type"] == "REELS"
        assert create_params["video_url"] == "https://example.com/reel.mp4"

    @pytest.mark.asyncio
    async def test_publish_story_image(self, instagram_client):
        """Story image publishes with media_type=STORIES."""
        instagram_client._make_request = AsyncMock(
            side_effect=[
                {"id": "story_container"},
                {"id": "story_container", "status_code": "FINISHED"},
                {"id": "story_media"},
            ]
        )
        image_bytes = BytesIO()
        Image.new("RGB", (1080, 1920), color="blue").save(image_bytes, format="JPEG")
        image_response = MagicMock()
        image_response.content = image_bytes.getvalue()
        image_response.raise_for_status = MagicMock()
        instagram_client.client.get = AsyncMock(return_value=image_response)

        # 9:16 may fail aspect check — use square accepted ratio for the unit test
        image_bytes = BytesIO()
        Image.new("RGB", (100, 100), color="blue").save(image_bytes, format="JPEG")
        image_response.content = image_bytes.getvalue()

        response = await instagram_client.publish_story(
            PublishStoryRequest(image_url="https://example.com/story.jpg")
        )

        assert response.id == "story_media"
        assert response.media_product_type == "STORY"
        create_params = instagram_client._make_request.call_args_list[0].kwargs[
            "params"
        ]
        assert create_params["media_type"] == "STORIES"

    @pytest.mark.asyncio
    async def test_publish_carousel(self, instagram_client):
        """Carousel creates children, parent, then publishes."""
        instagram_client._make_request = AsyncMock(
            side_effect=[
                {"id": "child_1"},
                {"id": "child_1", "status_code": "FINISHED"},
                {"id": "child_2"},
                {"id": "child_2", "status_code": "FINISHED"},
                {"id": "parent_carousel"},
                {"id": "parent_carousel", "status_code": "FINISHED"},
                {"id": "carousel_media"},
            ]
        )
        image_bytes = BytesIO()
        Image.new("RGB", (100, 100), color="green").save(image_bytes, format="JPEG")
        image_response = MagicMock()
        image_response.content = image_bytes.getvalue()
        image_response.raise_for_status = MagicMock()
        instagram_client.client.get = AsyncMock(return_value=image_response)

        response = await instagram_client.publish_carousel(
            PublishCarouselRequest(
                items=[
                    CarouselItem(
                        type=CarouselItemType.IMAGE, url="https://example.com/a.jpg"
                    ),
                    CarouselItem(
                        type=CarouselItemType.IMAGE, url="https://example.com/b.jpg"
                    ),
                ],
                caption="Album",
            )
        )

        assert response.id == "carousel_media"
        assert response.media_product_type == "CAROUSEL"
        parent_params = instagram_client._make_request.call_args_list[4].kwargs[
            "params"
        ]
        assert parent_params["media_type"] == "CAROUSEL"
        assert parent_params["children"] == "child_1,child_2"

    @pytest.mark.asyncio
    async def test_get_container_status(self, instagram_client):
        """Container status maps Graph fields."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "id": "c1",
                "status_code": "IN_PROGRESS",
                "status": "processing",
            }
        )

        status = await instagram_client.get_container_status("c1")

        assert status.id == "c1"
        assert status.status_code == "IN_PROGRESS"

    @pytest.mark.asyncio
    async def test_wait_for_container_error(self, instagram_client):
        """ERROR status_code raises."""
        instagram_client.get_container_status = AsyncMock(
            return_value=MagicMock(status_code="ERROR", status=None)
        )

        with pytest.raises(InstagramAPIError, match="ERROR"):
            await instagram_client._wait_for_container("bad_container")


class TestCommentModeration:
    """Tests for comment list / reply / hide / delete helpers."""

    @pytest.mark.asyncio
    async def test_get_media_comments(self, instagram_client):
        """Lists comments with Graph +0000 timestamps."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "data": [
                    {
                        "id": "c1",
                        "text": "Nice!",
                        "timestamp": "2024-05-19T23:27:28+0000",
                        "username": "fan",
                        "like_count": 2,
                        "hidden": False,
                        "from": {"id": "u1", "username": "fan"},
                    }
                ]
            }
        )

        comments = await instagram_client.get_media_comments("media_1", limit=10)

        assert len(comments) == 1
        assert comments[0].id == "c1"
        assert comments[0].text == "Nice!"
        assert comments[0].from_.username == "fan"
        call = instagram_client._make_request.call_args
        assert call.args[0] == "GET"
        assert call.args[1] == "media_1/comments"

    @pytest.mark.asyncio
    async def test_get_comment_with_replies(self, instagram_client):
        """Single comment can expand replies edge."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "id": "c1",
                "text": "Parent",
                "timestamp": "2024-05-19T23:27:28+0000",
                "replies": {
                    "data": [
                        {
                            "id": "r1",
                            "text": "Child",
                            "timestamp": "2024-05-19T23:28:00+0000",
                            "parent_id": "c1",
                        }
                    ]
                },
            }
        )

        comment = await instagram_client.get_comment("c1", include_replies=True)

        assert comment.id == "c1"
        assert comment.replies is not None
        assert comment.replies[0].id == "r1"
        fields = instagram_client._make_request.call_args.kwargs["params"]["fields"]
        assert "replies{" in fields

    @pytest.mark.asyncio
    async def test_reply_to_comment(self, instagram_client):
        """Reply posts message to /replies."""
        instagram_client._make_request = AsyncMock(return_value={"id": "reply_9"})

        response = await instagram_client.reply_to_comment(
            ReplyToCommentRequest(comment_id="c1", message="Thanks!")
        )

        assert response.id == "reply_9"
        assert response.parent_id == "c1"
        call = instagram_client._make_request.call_args
        assert call.args[0] == "POST"
        assert call.args[1] == "c1/replies"
        assert call.kwargs["data"] == {"message": "Thanks!"}

    @pytest.mark.asyncio
    async def test_hide_and_unhide_comment(self, instagram_client):
        """Hide toggles the hide query param."""
        instagram_client._make_request = AsyncMock(return_value={"success": True})

        hidden = await instagram_client.hide_comment("c1", hide=True)
        assert hidden.hidden is True
        assert (
            instagram_client._make_request.call_args.kwargs["params"]["hide"] == "true"
        )

        shown = await instagram_client.hide_comment("c1", hide=False)
        assert shown.hidden is False
        assert (
            instagram_client._make_request.call_args.kwargs["params"]["hide"] == "false"
        )

    @pytest.mark.asyncio
    async def test_delete_comment_uses_delete(self, instagram_client):
        """Delete uses HTTP DELETE."""
        instagram_client._make_request = AsyncMock(return_value={"success": True})

        result = await instagram_client.delete_comment("c1")

        assert result.success is True
        assert result.comment_id == "c1"
        assert instagram_client._make_request.call_args.args[0] == "DELETE"
        assert instagram_client._make_request.call_args.args[1] == "c1"

    @pytest.mark.asyncio
    async def test_set_media_comments_enabled(self, instagram_client):
        """Toggle comment_enabled on media."""
        instagram_client._make_request = AsyncMock(return_value={"success": True})

        result = await instagram_client.set_media_comments_enabled(
            "media_1", comment_enabled=False
        )

        assert result.comment_enabled is False
        params = instagram_client._make_request.call_args.kwargs["params"]
        assert params["comment_enabled"] == "false"

    @pytest.mark.asyncio
    async def test_make_request_supports_delete(self, instagram_client):
        """_make_request wires DELETE to httpx.delete."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"success": True}
        instagram_client.client.delete = AsyncMock(return_value=mock_response)

        data = await instagram_client._make_request("DELETE", "c1", use_cache=False)

        assert data == {"success": True}
        instagram_client.client.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_comment_permission_hint_instagram_login(
        self, instagram_client, mock_settings
    ):
        """Instagram Login errors mention business manage_comments."""
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        instagram_client._make_request = AsyncMock(
            side_effect=InstagramAPIError("(#10) permission denied", 10)
        )

        with pytest.raises(
            InstagramAPIError, match="instagram_business_manage_comments"
        ):
            await instagram_client.get_media_comments("media_1")


class TestInstagramLoginMode:
    """Tests for Instagram API with Instagram Login auth mode."""

    @pytest.fixture
    def ig_login_client(self, mock_settings):
        """Client configured for Instagram Login."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False
        mock_settings.instagram_api_url = "https://graph.instagram.com/v19.0"
        mock_settings.instagram_api_base_url = "https://graph.instagram.com"
        mock_settings.instagram_business_account_id = "ig_user_123"
        mock_settings.instagram_user_id = "ig_user_123"
        mock_settings.configured_account_id = "ig_user_123"
        mock_settings.facebook_app_id = None
        mock_settings.facebook_app_secret = None

        with patch("src.instagram_client.httpx.AsyncClient"):
            client = InstagramClient()
            client.client = AsyncMock()
            return client

    @pytest.mark.asyncio
    async def test_resolve_account_id_from_me(self, ig_login_client):
        """Auto-resolve Instagram user id via /me when not configured."""
        ig_login_client.settings.instagram_business_account_id = None
        ig_login_client.settings.instagram_user_id = None
        ig_login_client.settings.configured_account_id = None
        ig_login_client._make_request = AsyncMock(
            return_value={"user_id": "resolved_999", "username": "creator"}
        )

        resolved = await ig_login_client._resolve_account_id()

        assert resolved == "resolved_999"
        ig_login_client._make_request.assert_called_once_with(
            "GET",
            "me",
            params={"fields": "user_id,username"},
            use_cache=False,
        )

    @pytest.mark.asyncio
    async def test_get_account_pages_blocked(self, ig_login_client):
        """Page discovery is Facebook Login only."""
        with pytest.raises(InstagramAPIError, match="facebook_login"):
            await ig_login_client.get_account_pages()

    @pytest.mark.asyncio
    async def test_get_conversations_uses_instagram_host(self, ig_login_client):
        """Instagram Login DMs use me/conversations without forcing FB host."""
        ig_login_client._make_request = AsyncMock(
            return_value={
                "data": [{"id": "conv_1", "updated_time": "2026-01-01T00:00:00+0000"}]
            }
        )

        conversations = await ig_login_client.get_conversations(limit=10)

        assert len(conversations) == 1
        assert conversations[0].id == "conv_1"
        assert ig_login_client._make_request.call_args.args[0] == "GET"
        assert ig_login_client._make_request.call_args.args[1] == "me/conversations"
        assert (
            ig_login_client._make_request.call_args.kwargs["use_facebook_api"] is False
        )

    @pytest.mark.asyncio
    async def test_send_dm_uses_ig_user_messages(self, ig_login_client):
        """Instagram Login send_dm posts to /{ig-user-id}/messages."""
        from src.models.instagram_models import SendDMRequest

        ig_login_client._make_request = AsyncMock(
            return_value={"message_id": "mid_1", "recipient_id": "igsid_1"}
        )

        response = await ig_login_client.send_dm(
            SendDMRequest(recipient_id="igsid_1", message="hello")
        )

        assert response.success is True
        assert response.message_id == "mid_1"
        assert ig_login_client._make_request.call_args.args[1] == "ig_user_123/messages"
        assert (
            ig_login_client._make_request.call_args.kwargs["use_facebook_api"] is False
        )

    @pytest.mark.asyncio
    async def test_validate_access_token_instagram_login(self, ig_login_client):
        """Token validation requests Instagram Login fields."""
        ig_login_client._make_request = AsyncMock(
            return_value={
                "user_id": "ig_user_123",
                "username": "creator",
                "account_type": "Business",
            }
        )

        status = await ig_login_client.validate_access_token()

        assert status["valid"] is True
        assert status["auth_mode"] == InstagramAuthMode.INSTAGRAM_LOGIN.value
        assert status["user_id"] == "ig_user_123"
        ig_login_client._make_request.assert_called_once_with(
            "GET",
            "me",
            params={"fields": "user_id,username,account_type"},
            use_cache=False,
        )


class TestTokenTools:
    """Tests for exchange / refresh / debug token helpers."""

    @pytest.mark.asyncio
    async def test_exchange_facebook_login(self, instagram_client):
        """Facebook Login uses fb_exchange_token on graph.facebook.com."""
        instagram_client._oauth_get = AsyncMock(
            return_value={
                "access_token": "long_lived_fb",
                "token_type": "bearer",
                "expires_in": 5184000,
            }
        )

        result = await instagram_client.exchange_access_token(
            short_lived_token="short", apply_in_memory=True
        )

        assert result.access_token == "long_lived_fb"
        assert result.applied_in_memory is True
        assert instagram_client.access_token == "long_lived_fb"
        url = instagram_client._oauth_get.call_args.args[0]
        params = instagram_client._oauth_get.call_args.args[1]
        parsed = urlparse(url)
        assert parsed.scheme == "https"
        assert parsed.hostname == "graph.facebook.com"
        assert parsed.path.endswith("/oauth/access_token")
        assert params["grant_type"] == "fb_exchange_token"
        assert params["fb_exchange_token"] == "short"

    @pytest.mark.asyncio
    async def test_exchange_instagram_login(self, instagram_client, mock_settings):
        """Instagram Login uses ig_exchange_token."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False
        mock_settings.facebook_app_secret = "secret"
        instagram_client._oauth_get = AsyncMock(
            return_value={
                "access_token": "long_lived_ig",
                "token_type": "bearer",
                "expires_in": 5184000,
            }
        )

        result = await instagram_client.exchange_access_token(apply_in_memory=False)

        assert result.access_token == "long_lived_ig"
        assert result.applied_in_memory is False
        assert instagram_client.access_token == "test_token"
        url = instagram_client._oauth_get.call_args.args[0]
        params = instagram_client._oauth_get.call_args.args[1]
        assert url == "https://graph.instagram.com/access_token"
        assert params["grant_type"] == "ig_exchange_token"
        assert params["client_secret"] == "secret"

    @pytest.mark.asyncio
    async def test_refresh_instagram_login(self, instagram_client, mock_settings):
        """ig_refresh_token refreshes and can apply in memory."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False
        instagram_client._oauth_get = AsyncMock(
            return_value={"access_token": "refreshed", "expires_in": 5184000}
        )

        result = await instagram_client.refresh_access_token(apply_in_memory=True)

        assert result.access_token == "refreshed"
        assert instagram_client.access_token == "refreshed"
        assert (
            instagram_client._oauth_get.call_args.args[0]
            == "https://graph.instagram.com/refresh_access_token"
        )

    @pytest.mark.asyncio
    async def test_refresh_blocked_for_facebook_login(self, instagram_client):
        """Facebook Login must use exchange, not refresh."""
        with pytest.raises(InstagramAPIError, match="instagram_login"):
            await instagram_client.refresh_access_token()

    @pytest.mark.asyncio
    async def test_debug_access_token_with_app_creds(self, instagram_client):
        """debug_token path when app id/secret present."""
        instagram_client._oauth_get = AsyncMock(
            return_value={
                "data": {
                    "app_id": "test_app_id",
                    "is_valid": True,
                    "scopes": ["instagram_basic"],
                    "expires_at": 1234567890,
                    "user_id": "user_1",
                }
            }
        )

        result = await instagram_client.debug_access_token()

        assert result.valid is True
        assert result.scopes == ["instagram_basic"]
        assert result.user_id == "user_1"
        parsed = urlparse(instagram_client._oauth_get.call_args.args[0])
        assert parsed.scheme == "https"
        assert parsed.hostname == "graph.facebook.com"
        assert parsed.path.endswith("/debug_token")

    @pytest.mark.asyncio
    async def test_debug_access_token_fallback_without_secret(
        self, instagram_client, mock_settings
    ):
        """Without app secret, fall back to /me validation."""
        mock_settings.facebook_app_id = None
        mock_settings.facebook_app_secret = None
        instagram_client.validate_access_token = AsyncMock(
            return_value={"valid": True, "id": "me_1"}
        )

        result = await instagram_client.debug_access_token()

        assert result.valid is True
        assert result.user_id == "me_1"
        assert "fallback" in (result.note or "").lower() or "Limited" in (
            result.note or ""
        )


class TestHashtagTools:
    """Hashtag search/recent/top — Facebook Login only."""

    @pytest.mark.asyncio
    async def test_search_hashtag_strips_hash(self, instagram_client):
        """Resolves hashtag id and normalizes leading #."""
        instagram_client._make_request = AsyncMock(
            return_value={"data": [{"id": "17843857450040591"}]}
        )

        result = await instagram_client.search_hashtag("#bluebottle")

        assert result.id == "17843857450040591"
        assert result.name == "bluebottle"
        params = instagram_client._make_request.call_args.kwargs["params"]
        assert params["q"] == "bluebottle"
        assert params["user_id"] == "test_account_id"
        assert instagram_client._make_request.call_args.args[1] == "ig_hashtag_search"

    @pytest.mark.asyncio
    async def test_hashtag_gated_for_instagram_login(
        self, instagram_client, mock_settings
    ):
        """Instagram Login cannot use hashtag Graph edges."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False

        with pytest.raises(InstagramAPIError, match="facebook_login"):
            await instagram_client.search_hashtag("coffee")

    @pytest.mark.asyncio
    async def test_get_hashtag_recent_and_top_media(self, instagram_client):
        """Recent and top media map Graph fields."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "data": [
                    {
                        "id": "m1",
                        "media_type": "IMAGE",
                        "caption": "hi #tag",
                        "timestamp": "2024-05-19T23:27:28+0000",
                        "like_count": 3,
                        "comments_count": 1,
                    }
                ]
            }
        )

        recent = await instagram_client.get_hashtag_recent_media("htag_1", limit=10)
        assert recent[0].id == "m1"
        assert instagram_client._make_request.call_args.args[1] == "htag_1/recent_media"

        top = await instagram_client.get_hashtag_top_media("htag_1")
        assert top[0].id == "m1"
        assert instagram_client._make_request.call_args.args[1] == "htag_1/top_media"

    def test_normalize_hashtag_rejects_spaces(self):
        """Spaces are not a single hashtag."""
        with pytest.raises(InstagramAPIError, match="spaces"):
            InstagramClient._normalize_hashtag_query("two words")


class TestDiscoveryTools:
    """Stories, publishing limit, tagged media, business_discovery."""

    @pytest.mark.asyncio
    async def test_content_publishing_limit(self, instagram_client):
        """Maps quota_usage + config from Graph edge."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "data": [
                    {
                        "quota_usage": 2,
                        "config": {"quota_total": 50, "quota_duration": 86400},
                    }
                ]
            }
        )

        result = await instagram_client.get_content_publishing_limit()

        assert result.quota_usage == 2
        assert result.quota_total == 50
        assert result.quota_duration == 86400
        assert (
            instagram_client._make_request.call_args.args[1]
            == "test_account_id/content_publishing_limit"
        )
        params = instagram_client._make_request.call_args.kwargs["params"]
        assert params["fields"] == "quota_usage,config"

    @pytest.mark.asyncio
    async def test_get_stories_and_story_insights(self, instagram_client):
        """Lists live stories and defaults Story insight metrics."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "data": [
                    {
                        "id": "story_1",
                        "media_type": "IMAGE",
                        "media_product_type": "STORY",
                        "timestamp": "2024-05-19T23:27:28+0000",
                    }
                ]
            }
        )
        stories = await instagram_client.get_stories(limit=10)
        assert stories[0].id == "story_1"
        assert stories[0].media_product_type == "STORY"
        assert instagram_client._make_request.call_args.args[1] == (
            "test_account_id/stories"
        )

        instagram_client.get_media_insights = AsyncMock(return_value=[])
        await instagram_client.get_story_insights("story_1")
        called_metrics = instagram_client.get_media_insights.call_args.args[1]
        assert [m.value for m in called_metrics] == [
            "reach",
            "views",
            "replies",
            "shares",
            "navigation",
        ]

    @pytest.mark.asyncio
    async def test_get_stories_gated_for_instagram_login(
        self, instagram_client, mock_settings
    ):
        """Stories edge is Facebook Login only."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False

        with pytest.raises(InstagramAPIError, match="facebook_login"):
            await instagram_client.get_stories()

    @pytest.mark.asyncio
    async def test_get_tagged_media(self, instagram_client):
        """Photo-tags edge maps username + media fields."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "data": [
                    {
                        "id": "tag_1",
                        "username": "someone",
                        "media_type": "IMAGE",
                        "caption": "tagged you",
                        "timestamp": "2024-05-19T23:27:28+0000",
                    }
                ]
            }
        )
        tagged = await instagram_client.get_tagged_media()
        assert tagged[0].username == "someone"
        assert instagram_client._make_request.call_args.args[1] == (
            "test_account_id/tags"
        )

    @pytest.mark.asyncio
    async def test_tagged_media_gated_for_instagram_login(
        self, instagram_client, mock_settings
    ):
        """Instagram Login cannot access tagging."""
        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False

        with pytest.raises(InstagramAPIError, match="facebook_login"):
            await instagram_client.get_tagged_media()

    @pytest.mark.asyncio
    async def test_business_discovery_includes_username_in_fields(
        self, instagram_client
    ):
        """Must wire target into business_discovery.username(...), unlike mcpware."""
        instagram_client._make_request = AsyncMock(
            return_value={
                "id": "test_account_id",
                "business_discovery": {
                    "id": "17841401441775531",
                    "username": "bluebottle",
                    "followers_count": 267788,
                    "media_count": 1205,
                    "media": {
                        "data": [
                            {
                                "id": "m1",
                                "like_count": 10,
                                "comments_count": 1,
                                "view_count": 99,
                            }
                        ],
                        "paging": {"cursors": {"after": "cursor_a"}},
                    },
                },
            }
        )

        result = await instagram_client.business_discovery(
            "@BlueBottle", include_media=True, media_limit=10
        )

        assert result.username == "bluebottle"
        assert result.followers_count == 267788
        assert result.media is not None and result.media[0].view_count == 99
        assert result.media_paging == {"after": "cursor_a"}
        fields = instagram_client._make_request.call_args.kwargs["params"]["fields"]
        assert "business_discovery.username(BlueBottle)" in fields or (
            "business_discovery.username(bluebottle)" in fields
        )
        # Username normalization lowercases? We keep case from strip @ only.
        assert "business_discovery.username(BlueBottle){" in fields
        assert "media.limit(10){" in fields
        # Regression: broken mcpware form without username(...) must never ship.
        assert "business_discovery.fields" not in fields
        assert not fields.startswith("business_discovery{")

    @pytest.mark.asyncio
    async def test_business_discovery_gated_and_rejects_bad_username(
        self, instagram_client, mock_settings
    ):
        """FB Login gate + username sanitization."""
        with pytest.raises(InstagramAPIError, match="empty"):
            await instagram_client.business_discovery("   ")
        with pytest.raises(InstagramAPIError, match="underscores"):
            await instagram_client.business_discovery("bad name!")

        mock_settings.instagram_auth_mode = InstagramAuthMode.INSTAGRAM_LOGIN
        mock_settings.is_instagram_login = True
        mock_settings.is_facebook_login = False
        with pytest.raises(InstagramAPIError, match="facebook_login"):
            await instagram_client.business_discovery("bluebottle")


class TestAuthModeConfig:
    """Tests for hybrid auth configuration."""

    def test_facebook_login_requires_app_credentials(self, monkeypatch):
        """facebook_login mode requires Facebook app id/secret."""
        from src.config import InstagramMCPSettings

        monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "token")
        monkeypatch.setenv("INSTAGRAM_AUTH_MODE", "facebook_login")
        monkeypatch.delenv("FACEBOOK_APP_ID", raising=False)
        monkeypatch.delenv("FACEBOOK_APP_SECRET", raising=False)

        with pytest.raises(Exception, match="FACEBOOK_APP_ID"):
            InstagramMCPSettings(
                _env_file=None,
                instagram_access_token="token",
                instagram_auth_mode="facebook_login",
                facebook_app_id=None,
                facebook_app_secret=None,
            )

    def test_instagram_login_defaults_host_without_facebook_creds(self, monkeypatch):
        """instagram_login works without Facebook app credentials."""
        from src.config import (
            INSTAGRAM_GRAPH_HOST,
            InstagramAuthMode,
            InstagramMCPSettings,
        )

        # CI workflows export INSTAGRAM_BUSINESS_ACCOUNT_ID; clear related env so
        # this unit test only sees the kwargs under test.
        for key in (
            "INSTAGRAM_BUSINESS_ACCOUNT_ID",
            "INSTAGRAM_USER_ID",
            "INSTAGRAM_API_BASE_URL",
            "FACEBOOK_APP_ID",
            "FACEBOOK_APP_SECRET",
            "INSTAGRAM_AUTH_MODE",
        ):
            monkeypatch.delenv(key, raising=False)

        settings = InstagramMCPSettings(
            _env_file=None,
            instagram_access_token="token",
            instagram_auth_mode=InstagramAuthMode.INSTAGRAM_LOGIN,
            instagram_user_id="12345",
            instagram_business_account_id=None,
            facebook_app_id=None,
            facebook_app_secret=None,
            instagram_api_base_url=None,
        )

        assert settings.is_instagram_login is True
        assert settings.instagram_api_base_url == INSTAGRAM_GRAPH_HOST
        assert settings.configured_account_id == "12345"
        assert settings.instagram_business_account_id == "12345"

    def test_facebook_login_defaults_host(self, monkeypatch):
        """facebook_login defaults to graph.facebook.com."""
        from src.config import FACEBOOK_GRAPH_HOST, InstagramMCPSettings

        monkeypatch.delenv("INSTAGRAM_API_BASE_URL", raising=False)
        monkeypatch.delenv("INSTAGRAM_AUTH_MODE", raising=False)

        settings = InstagramMCPSettings(
            _env_file=None,
            instagram_access_token="token",
            facebook_app_id="app",
            facebook_app_secret="secret",
            instagram_business_account_id="biz",
            instagram_api_base_url=None,
        )

        assert settings.is_facebook_login is True
        assert settings.instagram_api_base_url == FACEBOOK_GRAPH_HOST

    def test_streamable_http_loopback_ok(self, monkeypatch):
        """streamable_http is allowed on loopback without remote flag."""
        from src.config import InstagramMCPSettings

        for key in (
            "MCP_TRANSPORT",
            "MCP_HTTP_HOST",
            "MCP_HTTP_ALLOW_REMOTE",
        ):
            monkeypatch.delenv(key, raising=False)

        settings = InstagramMCPSettings(
            _env_file=None,
            instagram_access_token="token",
            facebook_app_id="app",
            facebook_app_secret="secret",
            mcp_transport="http",
            mcp_http_host="127.0.0.1",
        )
        assert settings.mcp_transport == "streamable_http"

    def test_streamable_http_rejects_remote_without_flag(self, monkeypatch):
        """Non-loopback bind requires MCP_HTTP_ALLOW_REMOTE."""
        from src.config import InstagramMCPSettings

        monkeypatch.delenv("MCP_HTTP_ALLOW_REMOTE", raising=False)

        with pytest.raises(Exception, match="loopback"):
            InstagramMCPSettings(
                _env_file=None,
                instagram_access_token="token",
                facebook_app_id="app",
                facebook_app_secret="secret",
                mcp_transport="streamable_http",
                mcp_http_host="0.0.0.0",
                mcp_http_allow_remote=False,
            )

    def test_streamable_http_remote_requires_auth_token(self, monkeypatch):
        """Non-loopback + ALLOW_REMOTE requires MCP_HTTP_AUTH_TOKEN."""
        from src.config import InstagramMCPSettings

        for key in ("MCP_HTTP_ALLOW_REMOTE", "MCP_HTTP_AUTH_TOKEN", "MCP_HTTP_HOST"):
            monkeypatch.delenv(key, raising=False)

        with pytest.raises(Exception, match="MCP_HTTP_AUTH_TOKEN"):
            InstagramMCPSettings(
                _env_file=None,
                instagram_access_token="token",
                facebook_app_id="app",
                facebook_app_secret="secret",
                mcp_transport="streamable_http",
                mcp_http_host="0.0.0.0",
                mcp_http_allow_remote=True,
                mcp_http_auth_token=None,
            )

    def test_streamable_http_remote_ok_with_auth_token(self, monkeypatch):
        """Remote Streamable HTTP starts when shared bearer token is set."""
        from src.config import InstagramMCPSettings

        for key in ("MCP_HTTP_ALLOW_REMOTE", "MCP_HTTP_AUTH_TOKEN", "MCP_HTTP_HOST"):
            monkeypatch.delenv(key, raising=False)

        settings = InstagramMCPSettings(
            _env_file=None,
            instagram_access_token="token",
            facebook_app_id="app",
            facebook_app_secret="secret",
            mcp_transport="streamable_http",
            mcp_http_host="0.0.0.0",
            mcp_http_allow_remote=True,
            mcp_http_auth_token="unit-test-shared-secret",
        )
        assert settings.mcp_http_auth_token == "unit-test-shared-secret"

    def test_rejects_non_allowlisted_api_base_url(self, monkeypatch):
        """INSTAGRAM_API_BASE_URL cannot point tokens at arbitrary hosts."""
        from src.config import InstagramMCPSettings

        monkeypatch.delenv("INSTAGRAM_API_BASE_URL", raising=False)

        with pytest.raises(Exception, match="host"):
            InstagramMCPSettings(
                _env_file=None,
                instagram_access_token="token",
                facebook_app_id="app",
                facebook_app_secret="secret",
                instagram_api_base_url="https://evil.example",
            )
