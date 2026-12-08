"""Unit tests for security helpers (SSRF, Graph path, redaction, base URL)."""

import pytest

from src.security_utils import (
    assert_safe_outbound_url,
    normalize_graph_base_url,
    redact_sensitive_params,
    validate_graph_endpoint,
    validate_graph_object_id,
)


class TestRedactSensitiveParams:
    def test_redacts_access_token(self):
        out = redact_sensitive_params(
            {"access_token": "SECRET", "fields": "id", "limit": 10}
        )
        assert out["access_token"] == "[REDACTED]"
        assert out["fields"] == "id"
        assert out["limit"] == 10

    def test_empty(self):
        assert redact_sensitive_params(None) == {}
        assert redact_sensitive_params({}) == {}


class TestGraphObjectId:
    def test_accepts_numeric_and_opaque_ids(self):
        assert validate_graph_object_id("17841400000000000") == "17841400000000000"
        assert validate_graph_object_id("abc.DEF-123_x") == "abc.DEF-123_x"
        assert validate_graph_object_id("me") == "me"

    def test_rejects_path_injection(self):
        for bad in (
            "../oauth/access_token",
            "123/comments",
            "http://evil.com",
            "abc?x=1",
            "a#b",
            "",
            " ",
        ):
            with pytest.raises(ValueError):
                validate_graph_object_id(bad)


class TestGraphEndpoint:
    def test_allows_known_edges(self):
        assert validate_graph_endpoint("me/accounts") == "me/accounts"
        assert (
            validate_graph_endpoint("17841400000000000/insights")
            == "17841400000000000/insights"
        )
        assert validate_graph_endpoint("ig_hashtag_search") == "ig_hashtag_search"

    def test_rejects_traversal(self):
        with pytest.raises(ValueError):
            validate_graph_endpoint("../oauth/access_token")
        with pytest.raises(ValueError):
            validate_graph_endpoint("https://evil.example/x")


class TestNormalizeGraphBaseUrl:
    def test_allowlisted_hosts(self):
        assert (
            normalize_graph_base_url("https://graph.facebook.com/")
            == "https://graph.facebook.com"
        )
        assert (
            normalize_graph_base_url("https://graph.instagram.com")
            == "https://graph.instagram.com"
        )

    def test_rejects_other_hosts_and_http(self):
        with pytest.raises(ValueError, match="https"):
            normalize_graph_base_url("http://graph.facebook.com")
        with pytest.raises(ValueError, match="host"):
            normalize_graph_base_url("https://evil.example")
        with pytest.raises(ValueError, match="path"):
            normalize_graph_base_url("https://graph.facebook.com/v19.0")


class TestAssertSafeOutboundUrl:
    def test_rejects_http_and_private_ips(self):
        with pytest.raises(ValueError, match="https"):
            assert_safe_outbound_url("http://example.com/a.jpg")
        with pytest.raises(ValueError, match="blocked"):
            assert_safe_outbound_url("https://127.0.0.1/a.jpg")
        with pytest.raises(ValueError, match="blocked"):
            assert_safe_outbound_url("https://169.254.169.254/latest/meta-data/")
        with pytest.raises(ValueError, match="blocked"):
            assert_safe_outbound_url("https://10.0.0.5/img.jpg")
        with pytest.raises(ValueError, match="credentials"):
            assert_safe_outbound_url("https://user:pass@example.com/a.jpg")
