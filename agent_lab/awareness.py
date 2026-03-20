"""Code awareness: analyze what changed after a code agent runs.

After each code agent, inspects git diff to understand:
- Which files were modified/created/deleted
- Risk assessment (sensitive files, large changes)
- Dependency impact (imports, configs)

Results are written back into the shared state so subsequent
agents can make informed decisions.
"""

import re
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class ChangeAnalysis:
    """Analysis of code changes made by an agent."""
    files_modified: List[str] = field(default_factory=list)
    files_created: List[str] = field(default_factory=list)
    files_deleted: List[str] = field(default_factory=list)
    lines_added: int = 0
    lines_deleted: int = 0
    risk_level: str = "low"  # "low", "medium", "high"
    risk_reasons: List[str] = field(default_factory=list)
    affected_areas: List[str] = field(default_factory=list)  # "tests", "config", "api", "ui", etc.

    def to_dict(self) -> Dict:
        return {
            "files_modified": self.files_modified,
            "files_created": self.files_created,
            "files_deleted": self.files_deleted,
            "lines_added": self.lines_added,
            "lines_deleted": self.lines_deleted,
            "total_files": len(self.files_modified) + len(self.files_created) + len(self.files_deleted),
            "risk_level": self.risk_level,
            "risk_reasons": self.risk_reasons,
            "affected_areas": self.affected_areas,
        }


# Sensitive file patterns
SENSITIVE_PATTERNS = [
    (r'\.env', "environment config"),
    (r'secret|credential|password|token|key', "credentials/secrets"),
    (r'docker|Dockerfile|compose', "Docker config"),
    (r'\.github|\.gitlab|ci|cd', "CI/CD config"),
    (r'package\.json|requirements|Cargo\.toml|go\.mod', "dependency manifest"),
    (r'nginx|apache|server', "server config"),
    (r'migration', "database migration"),
]

# Area classification patterns
AREA_PATTERNS = [
    (r'test|spec|__test', "tests"),
    (r'config|settings|\.env|\.yaml|\.toml', "config"),
    (r'api|route|endpoint|handler', "api"),
    (r'ui|component|template|view|page', "ui"),
    (r'model|schema|entity|migration', "data"),
    (r'util|helper|lib|common', "utility"),
    (r'README|CHANGELOG|doc', "docs"),
]


def analyze_changes(work_dir: str, base_ref: str = "HEAD~1") -> ChangeAnalysis:
    """Analyze git changes since base_ref."""
    analysis = ChangeAnalysis()

    # Get diff stat
    try:
        stat = subprocess.run(
            ["git", "diff", "--stat", "--numstat", base_ref],
            capture_output=True, text=True, cwd=work_dir,
        )
        if stat.returncode != 0:
            # Try with unstaged changes
            stat = subprocess.run(
                ["git", "diff", "--stat", "--numstat"],
                capture_output=True, text=True, cwd=work_dir,
            )
    except Exception:
        return analysis

    # Parse numstat (added\tdeleted\tfilename)
    for line in stat.stdout.strip().split("\n"):
        parts = line.split("\t")
        if len(parts) >= 3:
            try:
                added = int(parts[0]) if parts[0] != "-" else 0
                deleted = int(parts[1]) if parts[1] != "-" else 0
                filename = parts[2]
                analysis.lines_added += added
                analysis.lines_deleted += deleted
                analysis.files_modified.append(filename)
            except ValueError:
                continue

    # Check for new/deleted files
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, cwd=work_dir,
        )
        for line in status.stdout.strip().split("\n"):
            if not line or len(line) < 3:
                continue
            code = line[:2].strip()
            filename = line[3:].strip()
            if code == "A" or code == "??":
                if filename not in analysis.files_created:
                    analysis.files_created.append(filename)
            elif code == "D":
                if filename not in analysis.files_deleted:
                    analysis.files_deleted.append(filename)
    except Exception:
        pass

    # Assess risk
    all_files = analysis.files_modified + analysis.files_created + analysis.files_deleted
    _assess_risk(analysis, all_files)
    _classify_areas(analysis, all_files)

    return analysis


def analyze_changes_between(work_dir: str, from_ref: str, to_ref: str) -> ChangeAnalysis:
    """Analyze changes between two git refs."""
    return analyze_changes(work_dir, base_ref=f"{from_ref}..{to_ref}")


def update_state_with_changes(state: Dict, agent_name: str, analysis: ChangeAnalysis) -> Dict:
    """Update shared state with change analysis from an agent."""
    from .state import apply_patch

    # Build state patch
    patch = {
        "last_changes": {
            "agent": agent_name,
            **analysis.to_dict(),
        },
    }

    # Accumulate files_modified across all agents
    existing_files = state.get("files_modified", [])
    new_files = list(set(existing_files + analysis.files_modified + analysis.files_created))
    patch["files_modified"] = new_files

    # Update risk level (keep highest)
    risk_order = {"low": 0, "medium": 1, "high": 2}
    current_risk = state.get("risk_level", "low")
    if risk_order.get(analysis.risk_level, 0) > risk_order.get(current_risk, 0):
        patch["risk_level"] = analysis.risk_level

    return apply_patch(state, patch)


def _assess_risk(analysis: ChangeAnalysis, files: List[str]):
    """Assess risk level based on what changed."""
    risk = 0

    # Large changes are riskier
    total_lines = analysis.lines_added + analysis.lines_deleted
    if total_lines > 500:
        risk = max(risk, 2)
        analysis.risk_reasons.append(f"large change ({total_lines} lines)")
    elif total_lines > 100:
        risk = max(risk, 1)
        analysis.risk_reasons.append(f"moderate change ({total_lines} lines)")

    # Many files is riskier
    if len(files) > 10:
        risk = max(risk, 2)
        analysis.risk_reasons.append(f"many files changed ({len(files)})")
    elif len(files) > 5:
        risk = max(risk, 1)

    # Sensitive files
    for f in files:
        for pattern, reason in SENSITIVE_PATTERNS:
            if re.search(pattern, f, re.IGNORECASE):
                risk = max(risk, 2)
                if reason not in analysis.risk_reasons:
                    analysis.risk_reasons.append(f"touches {reason}: {f}")
                break

    # Deletions are riskier
    if analysis.files_deleted:
        risk = max(risk, 1)
        analysis.risk_reasons.append(f"{len(analysis.files_deleted)} files deleted")

    analysis.risk_level = ["low", "medium", "high"][min(risk, 2)]


def _classify_areas(analysis: ChangeAnalysis, files: List[str]):
    """Classify which areas of the codebase were affected."""
    areas = set()
    for f in files:
        for pattern, area in AREA_PATTERNS:
            if re.search(pattern, f, re.IGNORECASE):
                areas.add(area)
                break
    analysis.affected_areas = sorted(areas)
