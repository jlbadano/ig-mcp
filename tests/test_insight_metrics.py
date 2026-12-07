"""
Unit tests for the insight metric definitions exposed by the MCP tools.

Graph API v27 replaced ``video_views`` with ``views``; the tool schema is
generated from the ``InsightMetric`` enum so the two must stay in sync.
"""

from src.instagram_mcp_server import MEDIA_INSIGHT_METRIC_NAMES
from src.models.instagram_models import InsightMetric


class TestInsightMetrics:
    """Test cases for insight metric definitions."""

    def test_video_views_replaced_by_views(self):
        """The removed video_views metric must be gone and views must exist."""
        assert InsightMetric.VIEWS.value == "views"
        assert "video_views" not in {metric.value for metric in InsightMetric}
        # Python alias retained; enum value is still "views" for the API.
        assert InsightMetric.VIDEO_VIEWS is InsightMetric.VIEWS

    def test_media_insight_tool_enum_matches_model(self):
        """Tool schema enum equals the enum values minus account-level metrics."""
        expected = [
            metric.value
            for metric in InsightMetric
            if metric is not InsightMetric.WEBSITE_CLICKS
        ]

        assert MEDIA_INSIGHT_METRIC_NAMES == expected
        assert "website_clicks" not in MEDIA_INSIGHT_METRIC_NAMES

    def test_graph_api_v27_reel_metrics_available(self):
        """Metrics documented for Reels in Graph API v27 are exposed."""
        for name in (
            "views",
            "total_interactions",
            "ig_reels_avg_watch_time",
            "ig_reels_video_view_total_time",
            "reels_skip_rate",
            "reposts",
        ):
            assert name in MEDIA_INSIGHT_METRIC_NAMES
