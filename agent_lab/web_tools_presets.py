"""Pre-built web tool definitions for agents.

Returns custom_tools lists ready to be added to AgentDef.
"""

from typing import Any, Dict, List


def get_web_tools() -> List[Dict[str, Any]]:
    """Return custom_tools list that gives an agent internet access."""
    return [
        {
            "name": "web_search",
            "type": "shell",
            "command": 'python -c "from agent_lab.web_tools import search; print(search(\'{query}\'))"',
            "description": "Search the web. Usage: {query} = your search query",
            "timeout": 30,
        },
        {
            "name": "web_fetch",
            "type": "shell",
            "command": 'python -c "from agent_lab.web_tools import fetch; print(fetch(\'{url}\'))"',
            "description": "Fetch and read a web page. Usage: {url} = page URL",
            "timeout": 30,
        },
        {
            "name": "web_scrape",
            "type": "shell",
            "command": 'python -c "from agent_lab.web_tools import scrape; print(scrape(\'{url}\', \'{selector}\'))"',
            "description": "Scrape a page with CSS selectors. Usage: {url} = page URL, {selector} = CSS selector",
            "timeout": 30,
        },
        {
            "name": "web_api",
            "type": "shell",
            "command": 'python -c "from agent_lab.web_tools import api_call; print(api_call(\'{method}\', \'{url}\'))"',
            "description": "Make a REST API call. Usage: {method} = GET/POST/PUT/DELETE, {url} = API URL",
            "timeout": 30,
        },
        {
            "name": "web_download",
            "type": "shell",
            "command": 'python -c "from agent_lab.web_tools import download; print(download(\'{url}\', \'{output}\'))"',
            "description": "Download a file. Usage: {url} = file URL, {output} = output path",
            "timeout": 60,
        },
    ]
