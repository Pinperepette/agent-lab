"""Internet tools for Agent Lab agents.

Provides web search, page fetching, scraping, API calls, and file downloads.
Used by agents via Bash: python -m agent_lab.web_tools <command> [args]

Uses SearXNG (local Docker) for search. Falls back to DuckDuckGo if unavailable.
Uses requests + BeautifulSoup for fetching and scraping.

Examples:
    python -m agent_lab.web_tools search "python security best practices"
    python -m agent_lab.web_tools fetch "https://docs.python.org/3/"
    python -m agent_lab.web_tools scrape "https://example.com" "h1,h2,p"
    python -m agent_lab.web_tools api GET "https://api.github.com/repos/user/repo"
    python -m agent_lab.web_tools download "https://example.com/data.csv" "data.csv"
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://localhost:8888")
TIMEOUT = 30
MAX_CONTENT_LENGTH = 8000
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _get_session():
    """Create a requests session with sensible defaults."""
    import requests
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    s.timeout = TIMEOUT
    return s


# ─── Search ───


def search(query: str, num_results: int = 10) -> str:
    """Search the web using SearXNG (local) or DuckDuckGo (fallback)."""
    import requests

    # Try SearXNG first
    try:
        r = requests.get(
            f"{SEARXNG_URL}/search",
            params={"q": query, "format": "json", "categories": "general"},
            timeout=10,
        )
        if r.status_code == 200:
            data = r.json()
            results = data.get("results", [])[:num_results]
            if results:
                lines = [f"Search results for: {query}\n"]
                for i, res in enumerate(results, 1):
                    lines.append(f"{i}. {res.get('title', 'No title')}")
                    lines.append(f"   URL: {res.get('url', '')}")
                    snippet = res.get("content", "")
                    if snippet:
                        lines.append(f"   {snippet[:200]}")
                    lines.append("")
                return "\n".join(lines)
    except Exception:
        pass

    # Fallback: DuckDuckGo HTML
    try:
        from bs4 import BeautifulSoup
        r = requests.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        soup = BeautifulSoup(r.text, "html.parser")
        results = soup.select(".result")[:num_results]
        if results:
            lines = [f"Search results for: {query}\n"]
            for i, res in enumerate(results, 1):
                title_el = res.select_one(".result__title a")
                snippet_el = res.select_one(".result__snippet")
                title = title_el.get_text(strip=True) if title_el else "No title"
                url = title_el.get("href", "") if title_el else ""
                snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                lines.append(f"{i}. {title}")
                lines.append(f"   URL: {url}")
                if snippet:
                    lines.append(f"   {snippet[:200]}")
                lines.append("")
            return "\n".join(lines)
    except Exception as e:
        return f"Search failed: {e}"

    return "No results found."


# ─── Fetch ───


def fetch(url: str, max_length: int = MAX_CONTENT_LENGTH) -> str:
    """Fetch a URL and extract readable text content."""
    from bs4 import BeautifulSoup

    session = _get_session()
    try:
        r = session.get(url, timeout=TIMEOUT)
        r.raise_for_status()
    except Exception as e:
        return f"Fetch failed: {e}"

    content_type = r.headers.get("content-type", "")

    # JSON response
    if "json" in content_type:
        try:
            return json.dumps(r.json(), indent=2, ensure_ascii=False)[:max_length]
        except Exception:
            return r.text[:max_length]

    # Plain text
    if "text/plain" in content_type:
        return r.text[:max_length]

    # HTML — extract readable text
    soup = BeautifulSoup(r.text, "html.parser")

    # Remove non-content elements
    for tag in soup(["script", "style", "nav", "header", "footer", "aside",
                     "form", "iframe", "noscript", "svg"]):
        tag.decompose()

    # Get text
    text = soup.get_text(separator="\n", strip=True)

    # Clean up excessive blank lines
    lines = [line for line in text.split("\n") if line.strip()]
    text = "\n".join(lines)

    if len(text) > max_length:
        text = text[:max_length] + "\n\n[... truncated]"

    return f"URL: {url}\nContent-Type: {content_type}\n\n{text}"


# ─── Scrape ───


def scrape(url: str, selector: str) -> str:
    """Scrape a URL using CSS selectors."""
    from bs4 import BeautifulSoup

    session = _get_session()
    try:
        r = session.get(url, timeout=TIMEOUT)
        r.raise_for_status()
    except Exception as e:
        return f"Scrape failed: {e}"

    soup = BeautifulSoup(r.text, "html.parser")
    elements = soup.select(selector)

    if not elements:
        return f"No elements found matching: {selector}"

    lines = [f"URL: {url}", f"Selector: {selector}", f"Found: {len(elements)} elements\n"]
    for i, el in enumerate(elements[:50], 1):  # Cap at 50 elements
        tag_name = el.name
        text = el.get_text(strip=True)[:300]
        attrs = ""
        if el.get("href"):
            attrs = f' href="{el["href"]}"'
        elif el.get("src"):
            attrs = f' src="{el["src"]}"'
        lines.append(f"{i}. <{tag_name}{attrs}> {text}")

    result = "\n".join(lines)
    if len(result) > MAX_CONTENT_LENGTH:
        result = result[:MAX_CONTENT_LENGTH] + "\n\n[... truncated]"
    return result


# ─── API ───


def api_call(method: str, url: str, body: Optional[str] = None,
             headers: Optional[Dict[str, str]] = None) -> str:
    """Make a REST API call."""
    import requests

    method = method.upper()
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    data = None
    if body:
        try:
            data = json.loads(body)
            req_headers["Content-Type"] = "application/json"
        except json.JSONDecodeError:
            data = body

    try:
        r = requests.request(
            method, url, json=data if isinstance(data, dict) else None,
            data=data if isinstance(data, str) else None,
            headers=req_headers, timeout=TIMEOUT,
        )
    except Exception as e:
        return f"API call failed: {e}"

    # Format response
    lines = [
        f"HTTP {r.status_code} {r.reason}",
        f"URL: {method} {url}",
    ]

    # Show relevant response headers
    for h in ["content-type", "x-ratelimit-remaining", "x-ratelimit-limit",
              "location", "www-authenticate"]:
        if h in r.headers:
            lines.append(f"{h}: {r.headers[h]}")

    lines.append("")

    # Body
    try:
        body_text = json.dumps(r.json(), indent=2, ensure_ascii=False)
    except Exception:
        body_text = r.text

    if len(body_text) > MAX_CONTENT_LENGTH:
        body_text = body_text[:MAX_CONTENT_LENGTH] + "\n\n[... truncated]"

    lines.append(body_text)
    return "\n".join(lines)


# ─── Download ───


def download(url: str, output_path: str) -> str:
    """Download a file from a URL."""
    session = _get_session()
    try:
        r = session.get(url, stream=True, timeout=TIMEOUT)
        r.raise_for_status()
    except Exception as e:
        return f"Download failed: {e}"

    content_type = r.headers.get("content-type", "unknown")
    total = 0

    with open(output_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            f.write(chunk)
            total += len(chunk)

    size_str = f"{total:,} bytes"
    if total > 1024 * 1024:
        size_str = f"{total / 1024 / 1024:.1f} MB"
    elif total > 1024:
        size_str = f"{total / 1024:.1f} KB"

    return f"Downloaded: {output_path}\nSize: {size_str}\nType: {content_type}"


# ─── CLI ───


def main():
    parser = argparse.ArgumentParser(
        prog="agent-lab-web",
        description="Internet tools for Agent Lab agents",
    )
    sub = parser.add_subparsers(dest="command")

    # search
    p_search = sub.add_parser("search", help="Search the web")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("-n", "--num", type=int, default=10, help="Number of results")

    # fetch
    p_fetch = sub.add_parser("fetch", help="Fetch and read a web page")
    p_fetch.add_argument("url", help="URL to fetch")
    p_fetch.add_argument("--max-length", type=int, default=MAX_CONTENT_LENGTH)

    # scrape
    p_scrape = sub.add_parser("scrape", help="Scrape a page with CSS selectors")
    p_scrape.add_argument("url", help="URL to scrape")
    p_scrape.add_argument("selector", help="CSS selector (e.g. 'h1,h2,p')")

    # api
    p_api = sub.add_parser("api", help="Make a REST API call")
    p_api.add_argument("method", help="HTTP method (GET, POST, PUT, DELETE)")
    p_api.add_argument("url", help="API URL")
    p_api.add_argument("body", nargs="?", default=None, help="Request body (JSON)")
    p_api.add_argument("--header", "-H", action="append", help="Header (key:value)")

    # download
    p_download = sub.add_parser("download", help="Download a file")
    p_download.add_argument("url", help="URL to download")
    p_download.add_argument("output", help="Output file path")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "search":
        print(search(args.query, args.num))
    elif args.command == "fetch":
        print(fetch(args.url, args.max_length))
    elif args.command == "scrape":
        print(scrape(args.url, args.selector))
    elif args.command == "api":
        hdrs = {}
        if hasattr(args, "header") and args.header:
            for h in args.header:
                k, v = h.split(":", 1)
                hdrs[k.strip()] = v.strip()
        print(api_call(args.method, args.url, args.body, hdrs or None))
    elif args.command == "download":
        print(download(args.url, args.output))


if __name__ == "__main__":
    main()
