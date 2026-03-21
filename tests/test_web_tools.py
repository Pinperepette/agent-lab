"""Tests for web tools (mocked — no real HTTP calls)."""

from unittest.mock import patch, MagicMock
import json

import pytest

from agent_lab.web_tools import search, fetch, scrape, api_call, download
from agent_lab.web_tools_presets import get_web_tools


# ─── Search ───


def _mock_searxng_response():
    """Create a mock SearXNG JSON response."""
    return {
        "results": [
            {"title": "Python Security", "url": "https://example.com/1", "content": "Security best practices"},
            {"title": "Web Security Guide", "url": "https://example.com/2", "content": "A guide to web security"},
        ]
    }


@patch("requests.get")
def test_search_searxng(mock_get):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = _mock_searxng_response()
    mock_get.return_value = mock_resp

    result = search("python security", 5)
    assert "Python Security" in result
    assert "https://example.com/1" in result
    assert "Security best practices" in result


@patch("requests.get")
def test_search_no_results(mock_get):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"results": []}
    mock_get.return_value = mock_resp

    result = search("nonexistent query xyz")
    # Should fallback to DuckDuckGo or return no results
    assert isinstance(result, str)


# ─── Fetch ───


@patch("agent_lab.web_tools._get_session")
def test_fetch_html(mock_session):
    session = MagicMock()
    resp = MagicMock()
    resp.headers = {"content-type": "text/html"}
    resp.text = "<html><body><h1>Title</h1><p>Content here</p><script>evil()</script></body></html>"
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    result = fetch("https://example.com")
    assert "Title" in result
    assert "Content here" in result
    assert "evil()" not in result  # Scripts removed


@patch("agent_lab.web_tools._get_session")
def test_fetch_json(mock_session):
    session = MagicMock()
    resp = MagicMock()
    resp.headers = {"content-type": "application/json"}
    resp.json.return_value = {"key": "value"}
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    result = fetch("https://api.example.com/data")
    assert '"key"' in result
    assert '"value"' in result


@patch("agent_lab.web_tools._get_session")
def test_fetch_truncation(mock_session):
    session = MagicMock()
    resp = MagicMock()
    resp.headers = {"content-type": "text/html"}
    resp.text = "<html><body>" + "<p>word </p>" * 5000 + "</body></html>"
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    result = fetch("https://example.com", max_length=100)
    assert len(result) < 500  # Should be truncated
    assert "truncated" in result


@patch("agent_lab.web_tools._get_session")
def test_fetch_error(mock_session):
    session = MagicMock()
    session.get.side_effect = Exception("Connection refused")
    mock_session.return_value = session

    result = fetch("https://nonexistent.example.com")
    assert "failed" in result.lower()


# ─── Scrape ───


@patch("agent_lab.web_tools._get_session")
def test_scrape_selectors(mock_session):
    session = MagicMock()
    resp = MagicMock()
    resp.text = '<html><body><h1>Title</h1><h2>Sub</h2><p>Text</p><div>Other</div></body></html>'
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    result = scrape("https://example.com", "h1,h2,p")
    assert "Title" in result
    assert "Sub" in result
    assert "Text" in result
    assert "Other" not in result  # div not selected
    assert "3 elements" in result


@patch("agent_lab.web_tools._get_session")
def test_scrape_no_match(mock_session):
    session = MagicMock()
    resp = MagicMock()
    resp.text = "<html><body><div>Hello</div></body></html>"
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    result = scrape("https://example.com", "h1")
    assert "No elements found" in result


# ─── API ───


@patch("requests.request")
def test_api_get(mock_req):
    resp = MagicMock()
    resp.status_code = 200
    resp.reason = "OK"
    resp.headers = {"content-type": "application/json"}
    resp.json.return_value = {"status": "ok"}
    resp.text = '{"status": "ok"}'
    mock_req.return_value = resp

    result = api_call("GET", "https://api.example.com/health")
    assert "200 OK" in result
    assert '"status"' in result


@patch("requests.request")
def test_api_post(mock_req):
    resp = MagicMock()
    resp.status_code = 201
    resp.reason = "Created"
    resp.headers = {"content-type": "application/json"}
    resp.json.return_value = {"id": 1}
    resp.text = '{"id": 1}'
    mock_req.return_value = resp

    result = api_call("POST", "https://api.example.com/users", '{"name": "test"}')
    assert "201" in result
    mock_req.assert_called_once()


@patch("requests.request")
def test_api_error(mock_req):
    mock_req.side_effect = Exception("Timeout")

    result = api_call("GET", "https://api.example.com/slow")
    assert "failed" in result.lower()


# ─── Download ───


@patch("agent_lab.web_tools._get_session")
def test_download(mock_session, tmp_path):
    session = MagicMock()
    resp = MagicMock()
    resp.headers = {"content-type": "text/csv"}
    resp.iter_content = MagicMock(return_value=[b"a,b\n1,2\n3,4\n"])
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mock_session.return_value = session

    out = str(tmp_path / "test.csv")
    result = download("https://example.com/data.csv", out)
    assert "Downloaded" in result
    assert "test.csv" in result
    assert "text/csv" in result


@patch("agent_lab.web_tools._get_session")
def test_download_error(mock_session):
    session = MagicMock()
    session.get.side_effect = Exception("404 Not Found")
    mock_session.return_value = session

    result = download("https://example.com/nope", "/tmp/nope")
    assert "failed" in result.lower()


# ─── Presets ───


def test_get_web_tools():
    tools = get_web_tools()
    assert isinstance(tools, list)
    assert len(tools) == 5

    names = {t["name"] for t in tools}
    assert "web_search" in names
    assert "web_fetch" in names
    assert "web_scrape" in names
    assert "web_api" in names
    assert "web_download" in names

    for t in tools:
        assert "command" in t
        assert "description" in t
        assert t["type"] == "shell"
