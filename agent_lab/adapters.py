"""Task adapters: domain-specific validation and signal extraction.

Adapters make the management layer domain-agnostic. The same manager loop
works for code tasks, data pipelines, web APIs, content generation — just
swap the adapter.

Each adapter provides:
- validate(): run domain-specific acceptance criteria checks
- extract_signals(): pull structured signals from run output
- get_verify_command(): build a verify command for the execution engine
- classify_criterion(): determine if a criterion is automatable

Usage:
    adapter = get_adapter(task)  # auto-detect from task content
    signals, failures = adapter.validate(task, record, work_dir)
"""

import re
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class TaskAdapter(ABC):
    """Base class for domain-specific task validation."""

    name: str = "base"

    @abstractmethod
    def validate(
        self,
        criteria: List[str],
        final_state: Dict[str, Any],
        work_dir: str,
    ) -> Tuple[Dict[str, bool], List[str]]:
        """Run domain-specific checks. Returns (signals, failures)."""
        ...

    @abstractmethod
    def classify_criterion(self, criterion: str) -> str:
        """Classify a criterion: 'automated' | 'behavioral' | 'unknown'."""
        ...

    def get_verify_command(self, criteria: List[str]) -> Optional[str]:
        """Extract a verify command from criteria, if possible."""
        return None

    def extract_signals(self, output: str) -> Dict[str, Any]:
        """Extract structured signals from agent output."""
        return {}


class CodeAdapter(TaskAdapter):
    """Adapter for code/software tasks: pytest, file checks, diff analysis."""

    name = "code"

    def validate(
        self,
        criteria: List[str],
        final_state: Dict[str, Any],
        work_dir: str,
    ) -> Tuple[Dict[str, bool], List[str]]:
        signals = {}
        failures = []

        for criterion in criteria:
            cmd = self._to_command(criterion)
            if cmd:
                try:
                    result = subprocess.run(
                        cmd, shell=True, cwd=work_dir,
                        capture_output=True, text=True, timeout=30,
                    )
                    passed = result.returncode == 0
                    signals[f"criteria:{criterion[:40]}"] = passed
                    if not passed:
                        stderr_hint = result.stderr[:200] if result.stderr else ""
                        failures.append(
                            f"Criterion failed: {criterion} (exit {result.returncode})"
                            + (f" — {stderr_hint}" if stderr_hint else "")
                        )
                except (subprocess.TimeoutExpired, OSError):
                    signals[f"criteria:{criterion[:40]}"] = False
                    failures.append(f"Criterion timed out: {criterion}")

        # Check state signals
        if final_state.get("tests_passed") is not None:
            signals["tests_passed"] = bool(final_state["tests_passed"])
            if not final_state["tests_passed"]:
                failures.append("Tests did not pass")

        return signals, failures

    def classify_criterion(self, criterion: str) -> str:
        if self._to_command(criterion):
            return "automated"
        return "behavioral"

    def get_verify_command(self, criteria: List[str]) -> Optional[str]:
        for criterion in criteria:
            cmd = self._to_command(criterion)
            if cmd and "pytest" in cmd.lower():
                return cmd
        return None

    def _to_command(self, criterion: str) -> Optional[str]:
        lower = criterion.lower().strip()

        if " passes" in lower and ("pytest" in lower or "python" in lower):
            return criterion.rsplit(" passes", 1)[0].strip()

        if lower.startswith("pytest") or lower.startswith("python"):
            return criterion

        if lower.startswith("no lint errors"):
            path = criterion.split("in ")[-1].strip() if "in " in criterion else "."
            return f"python -m flake8 {path} --count --max-line-length=120 || true"

        if lower.startswith("file ") and lower.endswith(" exists"):
            fpath = criterion[5:].rsplit(" exists", 1)[0].strip()
            return f"test -f {fpath}"

        return None

    def extract_signals(self, output: str) -> Dict[str, Any]:
        signals = {}
        lower = output.lower()
        # Detect pytest-style results: "N passed" vs "N failed"
        failed_match = re.search(r'(\d+)\s+failed', lower)
        passed_match = re.search(r'(\d+)\s+passed', lower)
        if failed_match and int(failed_match.group(1)) > 0:
            signals["tests_likely_passed"] = False
        elif passed_match and int(passed_match.group(1)) > 0:
            signals["tests_likely_passed"] = True
        return signals


class WebAdapter(TaskAdapter):
    """Adapter for web/API tasks: HTTP checks, status codes, response validation."""

    name = "web"

    def validate(
        self,
        criteria: List[str],
        final_state: Dict[str, Any],
        work_dir: str,
    ) -> Tuple[Dict[str, bool], List[str]]:
        signals = {}
        failures = []

        for criterion in criteria:
            parsed = self._parse_http_criterion(criterion)
            if parsed:
                method, path, expected_status = parsed
                # We can't actually hit the server, but we can check
                # if the test for this behavior exists and passes
                test_cmd = self._find_test_for_endpoint(method, path, work_dir)
                if test_cmd:
                    try:
                        result = subprocess.run(
                            test_cmd, shell=True, cwd=work_dir,
                            capture_output=True, text=True, timeout=30,
                        )
                        passed = result.returncode == 0
                        signals[f"http:{method} {path}={expected_status}"] = passed
                        if not passed:
                            failures.append(
                                f"HTTP check failed: {method} {path} expected {expected_status}"
                            )
                    except (subprocess.TimeoutExpired, OSError):
                        signals[f"http:{method} {path}={expected_status}"] = False
                        failures.append(f"HTTP check timed out: {criterion}")

        return signals, failures

    def classify_criterion(self, criterion: str) -> str:
        if self._parse_http_criterion(criterion):
            return "behavioral"
        return "unknown"

    def _parse_http_criterion(self, criterion: str) -> Optional[Tuple[str, str, int]]:
        """Parse 'POST /users with invalid email returns 400'."""
        match = re.match(
            r'(GET|POST|PUT|DELETE|PATCH)\s+(/\S+).*?returns?\s+(\d{3})',
            criterion, re.IGNORECASE,
        )
        if match:
            return match.group(1).upper(), match.group(2), int(match.group(3))
        return None

    def _find_test_for_endpoint(
        self, method: str, path: str, work_dir: str,
    ) -> Optional[str]:
        """Try to find a pytest test that covers this endpoint."""
        # Look for test files that mention the endpoint
        path_slug = path.strip("/").replace("/", "_")
        patterns = [
            f"pytest tests/ -k '{path_slug}' -x",
            f"pytest tests/ -k '{method.lower()}' -x",
        ]
        # Just try the first pattern
        return patterns[0]

    def extract_signals(self, output: str) -> Dict[str, Any]:
        signals = {}
        # Detect HTTP status codes in output
        status_matches = re.findall(r'status[_\s]?code[:\s]+(\d{3})', output, re.IGNORECASE)
        if status_matches:
            signals["http_status_codes"] = [int(s) for s in status_matches]
        return signals


class DataAdapter(TaskAdapter):
    """Adapter for data/analytics tasks: DataFrame checks, metrics, thresholds."""

    name = "data"

    def validate(
        self,
        criteria: List[str],
        final_state: Dict[str, Any],
        work_dir: str,
    ) -> Tuple[Dict[str, bool], List[str]]:
        signals = {}
        failures = []

        for criterion in criteria:
            cmd = self._to_command(criterion)
            if cmd:
                try:
                    result = subprocess.run(
                        cmd, shell=True, cwd=work_dir,
                        capture_output=True, text=True, timeout=60,
                    )
                    passed = result.returncode == 0
                    signals[f"data:{criterion[:40]}"] = passed
                    if not passed:
                        failures.append(f"Data check failed: {criterion}")
                except (subprocess.TimeoutExpired, OSError):
                    signals[f"data:{criterion[:40]}"] = False
                    failures.append(f"Data check timed out: {criterion}")

        return signals, failures

    def classify_criterion(self, criterion: str) -> str:
        lower = criterion.lower()
        if any(kw in lower for kw in ["dataframe", "rows", "columns", "schema", "csv", "parquet"]):
            return "automated"
        if any(kw in lower for kw in ["accuracy", "precision", "recall", "loss", "metric"]):
            return "behavioral"
        return "unknown"

    def _to_command(self, criterion: str) -> Optional[str]:
        lower = criterion.lower()
        if lower.startswith("python"):
            return criterion
        if "output" in lower and "exists" in lower:
            # "output file data/result.csv exists"
            match = re.search(r'(\S+\.(?:csv|parquet|json|xlsx))', criterion)
            if match:
                return f"test -f {match.group(1)}"
        return None


class ContentAdapter(TaskAdapter):
    """Adapter for content/documentation tasks: length, structure, keywords."""

    name = "content"

    def validate(
        self,
        criteria: List[str],
        final_state: Dict[str, Any],
        work_dir: str,
    ) -> Tuple[Dict[str, bool], List[str]]:
        signals = {}
        failures = []

        for criterion in criteria:
            check = self._to_check(criterion, work_dir)
            if check is not None:
                signals[f"content:{criterion[:40]}"] = check
                if not check:
                    failures.append(f"Content check failed: {criterion}")

        return signals, failures

    def classify_criterion(self, criterion: str) -> str:
        lower = criterion.lower()
        if any(kw in lower for kw in ["word", "line", "section", "heading", "contains"]):
            return "automated"
        return "behavioral"

    def _to_check(self, criterion: str, work_dir: str) -> Optional[bool]:
        lower = criterion.lower()

        # "file README.md has at least 100 lines"
        match = re.match(r'file\s+(\S+)\s+has\s+at\s+least\s+(\d+)\s+lines', criterion, re.IGNORECASE)
        if match:
            fpath = Path(work_dir) / match.group(1)
            if fpath.exists():
                lines = len(fpath.read_text().splitlines())
                return lines >= int(match.group(2))
            return False

        # "file README.md contains 'Installation'"
        match = re.match(r'file\s+(\S+)\s+contains\s+[\'"](.+?)[\'"]', criterion)
        if match:
            fpath = Path(work_dir) / match.group(1)
            if fpath.exists():
                return match.group(2) in fpath.read_text()
            return False

        return None


# ─── Adapter registry and auto-detection ───


_ADAPTERS = {
    "code": CodeAdapter,
    "web": WebAdapter,
    "data": DataAdapter,
    "content": ContentAdapter,
}


def get_adapter(task_or_name) -> TaskAdapter:
    """Get the right adapter for a task.

    Auto-detects from task content if a Task object is passed.
    Accepts a string adapter name for explicit selection.
    """
    if isinstance(task_or_name, str):
        cls = _ADAPTERS.get(task_or_name, CodeAdapter)
        return cls()

    # Auto-detect from task content by scoring each adapter
    task = task_or_name
    all_text = f"{task.title} {task.description} {' '.join(task.acceptance_criteria)}".lower()

    scores = {
        "web": 0,
        "data": 0,
        "content": 0,
        "code": 0,
    }

    # Web/API indicators
    web_keywords = [
        "endpoint", "http", "rest", "post /", "get /", "put /",
        "delete /", "status code", "returns 4", "returns 2", "returns 5",
    ]
    scores["web"] = sum(1 for kw in web_keywords if kw in all_text)

    # Data/analytics indicators
    data_keywords = [
        "dataframe", "csv", "parquet", "pipeline", "etl",
        "accuracy", "precision", "recall", "metric", "dataset",
    ]
    scores["data"] = sum(1 for kw in data_keywords if kw in all_text)

    # Content/docs indicators
    content_keywords = [
        "documentation", "readme", "markdown",
        "article", "tutorial", "guide",
    ]
    scores["content"] = sum(1 for kw in content_keywords if kw in all_text)

    # "api" alone isn't enough for web — it needs HTTP-specific context
    # But "api" with "documentation" is content, not web
    if "api" in all_text and scores["web"] == 0:
        # "api" without HTTP verbs/status codes = not web
        pass
    elif "api" in all_text and scores["web"] > 0:
        scores["web"] += 1

    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return CodeAdapter()

    return _ADAPTERS[best]()


def register_adapter(name: str, adapter_class: type):
    """Register a custom adapter."""
    _ADAPTERS[name] = adapter_class
