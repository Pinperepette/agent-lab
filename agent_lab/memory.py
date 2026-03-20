"""Memory layer for context compression between agents."""

import re
import subprocess
from typing import Dict, List, Optional


def compress_context(
    output: str,
    max_lines: int = 500,
    mode: str = "full",
    role_keywords: Optional[List[str]] = None,
) -> str:
    """Compress agent output based on the specified mode.

    Modes:
    - "full": truncate to max_lines
    - "summary": extract headers, code blocks, and conclusions
    - "relevant": filter paragraphs by role keywords
    """
    if mode == "full":
        return _truncate(output, max_lines)
    elif mode == "summary":
        return _summarize(output, max_lines)
    elif mode == "relevant":
        return _filter_relevant(output, max_lines, role_keywords or [])
    return _truncate(output, max_lines)


def _truncate(output: str, max_lines: int) -> str:
    """Simple truncation to max_lines."""
    lines = output.split("\n")
    if len(lines) <= max_lines:
        return output
    truncated = lines[:max_lines]
    truncated.append(f"\n[... truncated, {len(lines) - max_lines} more lines ...]")
    return "\n".join(truncated)


def _summarize(output: str, max_lines: int) -> str:
    """Extract headers, code blocks, and conclusion-like sections."""
    lines = output.split("\n")
    result = []
    in_code_block = False
    code_block_lines = []

    for line in lines:
        stripped = line.strip()

        # Track code blocks
        if stripped.startswith("```"):
            if in_code_block:
                # End of code block - include it
                code_block_lines.append(line)
                result.extend(code_block_lines)
                code_block_lines = []
                in_code_block = False
            else:
                in_code_block = True
                code_block_lines = [line]
            continue

        if in_code_block:
            code_block_lines.append(line)
            continue

        # Include headers
        if stripped.startswith("#"):
            result.append(line)
            continue

        # Include conclusion-like lines
        lower = stripped.lower()
        if any(kw in lower for kw in [
            "summary", "conclusion", "result", "recommend",
            "in summary", "to summarize", "overall", "final",
            "key finding", "key takeaway", "important",
        ]):
            result.append(line)
            continue

        # Include bullet points that start sections
        if stripped.startswith(("- **", "* **", "1.", "2.", "3.")):
            result.append(line)

    # If we extracted very little, fall back to truncation
    if len(result) < 5:
        return _truncate(output, max_lines)

    return _truncate("\n".join(result), max_lines)


def _filter_relevant(
    output: str, max_lines: int, keywords: List[str],
) -> str:
    """Filter paragraphs that contain any of the role keywords."""
    if not keywords:
        return _truncate(output, max_lines)

    paragraphs = re.split(r"\n\s*\n", output)
    relevant = []

    # Always include the first paragraph (usually introduction)
    if paragraphs:
        relevant.append(paragraphs[0])

    pattern = re.compile("|".join(re.escape(kw) for kw in keywords), re.IGNORECASE)

    for para in paragraphs[1:]:
        if pattern.search(para):
            relevant.append(para)

    # Always include the last paragraph (usually conclusion)
    if len(paragraphs) > 1 and paragraphs[-1] not in relevant:
        relevant.append(paragraphs[-1])

    if not relevant:
        return _truncate(output, max_lines)

    return _truncate("\n\n".join(relevant), max_lines)


def summarize_with_agent(
    output: str,
    work_dir: str = ".",
    max_output_lines: int = 100,
) -> str:
    """Use a lightweight Claude model to summarize very long output."""
    prompt = (
        "Summarize the following agent output concisely. "
        "Keep all key decisions, code changes, file paths, and conclusions. "
        "Remove verbose explanations and repeated content.\n\n"
        f"---\n{output}\n---"
    )

    try:
        result = subprocess.run(
            [
                "claude", "--print",
                "--model", "haiku",
                "--effort", "low",
                "--output-format", "text",
            ],
            input=prompt,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=60,
        )
        if result.returncode == 0 and result.stdout.strip():
            return _truncate(result.stdout.strip(), max_output_lines)
    except Exception:
        pass

    # Fallback to simple truncation
    return _truncate(output, max_output_lines)


def build_context_from_deps(
    context: Dict[str, str],
    context_mode: str = "full",
    max_context_lines: int = 500,
    role_keywords: Optional[List[str]] = None,
) -> str:
    """Build context string from dependency outputs with compression."""
    if not context:
        return ""

    parts = ["\n# Context from other agents"]
    for name, output in context.items():
        compressed = compress_context(
            output,
            max_lines=max_context_lines,
            mode=context_mode,
            role_keywords=role_keywords,
        )
        parts.append(f"\n## Output from '{name}':\n{compressed}")

    return "\n".join(parts)
