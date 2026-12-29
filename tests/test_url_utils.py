import pytest

from webpagekeep.domain.url_utils import normalize_url


def test_normalize_url_adds_https_when_scheme_is_missing():
    assert normalize_url("example.com/article") == "https://example.com/article"


def test_normalize_url_keeps_http_scheme():
    assert normalize_url("http://example.com") == "http://example.com"


@pytest.mark.parametrize("value", ["", "   ", "file:///tmp/page.html", "javascript:alert(1)", "https://"])
def test_normalize_url_rejects_invalid_or_unsupported_values(value):
    with pytest.raises(ValueError):
        normalize_url(value)


def test_normalize_url_accepts_host_and_port_without_scheme():
    assert normalize_url("localhost:8000/page") == "https://localhost:8000/page"
