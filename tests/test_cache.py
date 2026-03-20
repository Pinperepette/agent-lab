"""Tests for response cache."""

import json
import os
import tempfile
import time

import pytest

from agent_lab.cache import get_cached, save_cache, _cache_key


class TestCacheKey:
    def test_deterministic(self):
        k1 = _cache_key("sys", "prompt", "sonnet", "high")
        k2 = _cache_key("sys", "prompt", "sonnet", "high")
        assert k1 == k2

    def test_different_inputs(self):
        k1 = _cache_key("sys", "prompt1", "sonnet", "high")
        k2 = _cache_key("sys", "prompt2", "sonnet", "high")
        assert k1 != k2


class TestCache:
    def test_save_and_get(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            save_cache("sys", "prompt", "sonnet", "high", "output data", work_dir=tmpdir)
            result = get_cached("sys", "prompt", "sonnet", "high", ttl=3600, work_dir=tmpdir)
            assert result == "output data"

    def test_miss(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            result = get_cached("sys", "prompt", "sonnet", "high", ttl=3600, work_dir=tmpdir)
            assert result is None

    def test_ttl_zero_disabled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            save_cache("sys", "prompt", "sonnet", "high", "data", work_dir=tmpdir)
            result = get_cached("sys", "prompt", "sonnet", "high", ttl=0, work_dir=tmpdir)
            assert result is None

    def test_expired(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            save_cache("sys", "prompt", "sonnet", "high", "data", work_dir=tmpdir)

            # Manually set timestamp to the past
            cache_dir = os.path.join(tmpdir, ".agent-lab-cache")
            for f in os.listdir(cache_dir):
                path = os.path.join(cache_dir, f)
                data = json.loads(open(path).read())
                data["timestamp"] = time.time() - 10000
                open(path, "w").write(json.dumps(data))

            result = get_cached("sys", "prompt", "sonnet", "high", ttl=60, work_dir=tmpdir)
            assert result is None
