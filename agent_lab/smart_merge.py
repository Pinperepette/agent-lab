"""Smart merge: AI-powered git conflict resolution."""

import asyncio
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class ConflictBlock:
    """A single conflict block from a file."""
    file_path: str
    ours: str
    theirs: str
    start_line: int


def extract_conflicts(file_path: str) -> List[ConflictBlock]:
    """Parse git conflict markers from a file."""
    try:
        content = Path(file_path).read_text()
    except Exception:
        return []

    conflicts = []
    lines = content.split("\n")
    i = 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            start = i
            ours_lines = []
            theirs_lines = []
            in_ours = True
            i += 1
            while i < len(lines):
                if lines[i].startswith("======="):
                    in_ours = False
                    i += 1
                    continue
                if lines[i].startswith(">>>>>>>"):
                    conflicts.append(ConflictBlock(
                        file_path=file_path,
                        ours="\n".join(ours_lines),
                        theirs="\n".join(theirs_lines),
                        start_line=start + 1,
                    ))
                    break
                if in_ours:
                    ours_lines.append(lines[i])
                else:
                    theirs_lines.append(lines[i])
                i += 1
        i += 1

    return conflicts


def build_merge_prompt(conflicts: List[ConflictBlock], file_path: str) -> str:
    """Build a prompt for the AI to resolve merge conflicts."""
    parts = [
        f"Resolve the following git merge conflicts in `{file_path}`.",
        "Output ONLY the resolved file content, no explanations.",
        "Merge both changes intelligently — keep all functionality from both versions.",
        "",
    ]

    for i, conflict in enumerate(conflicts):
        parts.append(f"### Conflict {i + 1} (line {conflict.start_line})")
        parts.append("**Version A (current branch):**")
        parts.append(f"```\n{conflict.ours}\n```")
        parts.append("**Version B (incoming):**")
        parts.append(f"```\n{conflict.theirs}\n```")
        parts.append("")

    # Include full file so AI has context
    try:
        full_content = Path(file_path).read_text()
        parts.append("### Full file with conflict markers:")
        parts.append(f"```\n{full_content}\n```")
    except Exception:
        pass

    return "\n".join(parts)


def smart_merge_resolve(file_path: str, work_dir: str = ".") -> bool:
    """Resolve conflicts in a single file using AI.

    Returns True if resolution succeeded.
    """
    conflicts = extract_conflicts(file_path)
    if not conflicts:
        return True  # No conflicts to resolve

    prompt = build_merge_prompt(conflicts, file_path)

    try:
        result = subprocess.run(
            [
                "claude", "--print",
                "--model", "sonnet",
                "--effort", "high",
                "--output-format", "text",
            ],
            input=prompt,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=120,
        )

        if result.returncode != 0:
            return False

        resolved = result.stdout.strip()

        # Strip markdown code fences if present
        resolved = _strip_code_fences(resolved)

        if not resolved:
            return False

        # Verify no conflict markers remain
        if "<<<<<<<" in resolved or ">>>>>>>" in resolved:
            return False

        Path(file_path).write_text(resolved)
        return True

    except Exception:
        return False


async def smart_merge_resolve_async(file_path: str, work_dir: str = ".") -> bool:
    """Async version of smart_merge_resolve."""
    conflicts = extract_conflicts(file_path)
    if not conflicts:
        return True

    prompt = build_merge_prompt(conflicts, file_path)

    try:
        proc = await asyncio.create_subprocess_exec(
            "claude", "--print",
            "--model", "sonnet",
            "--effort", "high",
            "--output-format", "text",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=work_dir,
        )

        stdout, _ = await asyncio.wait_for(
            proc.communicate(input=prompt.encode()), timeout=120
        )

        if proc.returncode != 0:
            return False

        resolved = stdout.decode().strip()
        resolved = _strip_code_fences(resolved)

        if not resolved or "<<<<<<<" in resolved or ">>>>>>>" in resolved:
            return False

        Path(file_path).write_text(resolved)
        return True

    except Exception:
        return False


def attempt_smart_merge(branch: str, target: str, work_dir: str) -> str:
    """Attempt to merge a branch, using AI to resolve conflicts if needed.

    Returns "merged", "smart-merged", or "conflict: <details>".
    """
    # Try normal merge first
    result = subprocess.run(
        ["git", "merge", branch, "--no-edit"],
        capture_output=True, text=True, cwd=work_dir,
    )

    if result.returncode == 0:
        return "merged"

    # Find conflicted files
    conflict_output = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=U"],
        capture_output=True, text=True, cwd=work_dir,
    )
    conflicted_files = [
        f.strip() for f in conflict_output.stdout.strip().split("\n") if f.strip()
    ]

    if not conflicted_files:
        # Abort and report
        subprocess.run(["git", "merge", "--abort"], capture_output=True, cwd=work_dir)
        return f"conflict: {result.stderr}"

    # Try to resolve each file with AI
    all_resolved = True
    for file_name in conflicted_files:
        file_path = str(Path(work_dir) / file_name)
        if not smart_merge_resolve(file_path, work_dir):
            all_resolved = False
            break

    if all_resolved:
        # Stage resolved files and complete the merge
        subprocess.run(["git", "add", "-A"], capture_output=True, cwd=work_dir)
        subprocess.run(
            ["git", "commit", "--no-edit"],
            capture_output=True, cwd=work_dir,
        )
        return "smart-merged"

    # Failed — abort
    subprocess.run(["git", "merge", "--abort"], capture_output=True, cwd=work_dir)
    return f"conflict: smart merge failed for {', '.join(conflicted_files)}"


async def attempt_smart_merge_async(branch: str, target: str, work_dir: str) -> str:
    """Async version of attempt_smart_merge."""
    import shlex

    async def git(*args):
        proc = await asyncio.create_subprocess_exec(
            "git", *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=work_dir,
        )
        stdout, stderr = await proc.communicate()
        return proc.returncode, stdout.decode().strip(), stderr.decode().strip()

    # Try normal merge
    rc, _, stderr = await git("merge", branch, "--no-edit")
    if rc == 0:
        return "merged"

    # Find conflicted files
    rc, stdout, _ = await git("diff", "--name-only", "--diff-filter=U")
    conflicted_files = [f.strip() for f in stdout.split("\n") if f.strip()]

    if not conflicted_files:
        await git("merge", "--abort")
        return f"conflict: {stderr}"

    # Try AI resolution
    all_resolved = True
    for file_name in conflicted_files:
        file_path = str(Path(work_dir) / file_name)
        if not await smart_merge_resolve_async(file_path, work_dir):
            all_resolved = False
            break

    if all_resolved:
        await git("add", "-A")
        await git("commit", "--no-edit")
        return "smart-merged"

    await git("merge", "--abort")
    return f"conflict: smart merge failed for {', '.join(conflicted_files)}"


def _strip_code_fences(text: str) -> str:
    """Remove leading/trailing markdown code fences."""
    text = text.strip()
    if text.startswith("```"):
        # Remove first line (```lang)
        first_nl = text.index("\n") if "\n" in text else len(text)
        text = text[first_nl + 1:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()
