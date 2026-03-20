"""Response cache for agent executions."""

import hashlib
import json
import time
from pathlib import Path
from typing import Optional


CACHE_DIR = ".agent-lab-cache"


def _cache_key(system_prompt: str, prompt: str, model: str, effort: str) -> str:
    """Generate a SHA256 cache key from agent inputs."""
    raw = f"{system_prompt}\n---\n{prompt}\n---\n{model}\n---\n{effort}"
    return hashlib.sha256(raw.encode()).hexdigest()


def get_cached(
    system_prompt: str,
    prompt: str,
    model: str,
    effort: str,
    ttl: int,
    work_dir: str = ".",
) -> Optional[str]:
    """Return cached output if available and not expired, else None."""
    if ttl <= 0:
        return None

    cache_dir = Path(work_dir) / CACHE_DIR
    key = _cache_key(system_prompt, prompt, model, effort)
    cache_file = cache_dir / f"{key}.json"

    if not cache_file.exists():
        return None

    try:
        data = json.loads(cache_file.read_text())
        if time.time() - data.get("timestamp", 0) > ttl:
            cache_file.unlink(missing_ok=True)
            return None
        return data.get("output")
    except (json.JSONDecodeError, KeyError):
        cache_file.unlink(missing_ok=True)
        return None


def save_cache(
    system_prompt: str,
    prompt: str,
    model: str,
    effort: str,
    output: str,
    work_dir: str = ".",
) -> None:
    """Save agent output to cache."""
    cache_dir = Path(work_dir) / CACHE_DIR
    cache_dir.mkdir(exist_ok=True)

    key = _cache_key(system_prompt, prompt, model, effort)
    cache_file = cache_dir / f"{key}.json"

    data = {
        "timestamp": time.time(),
        "model": model,
        "effort": effort,
        "output": output,
    }
    cache_file.write_text(json.dumps(data, ensure_ascii=False))
