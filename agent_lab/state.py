"""Shared structured state for agent pipelines.

Every agent receives the current state as JSON in its prompt and can
emit state patches in its output via a fenced block:

```agent-lab-state
{"files_modified": ["src/foo.py"], "tests_passed": true}
```

Patches are merged (dict.update for dicts, replace for scalars/lists).
"""

import json
import re
from copy import deepcopy
from typing import Any, Dict, Optional


# Default empty state schema
DEFAULT_STATE = {
    "plan": {},
    "files_modified": [],
    "tests_passed": None,
    "issues": [],
    "decisions": [],
}


def create_initial_state(schema: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Create initial state from a user-defined schema or the default."""
    if schema:
        return deepcopy(schema)
    return deepcopy(DEFAULT_STATE)


def extract_state_patch(output: str) -> Optional[Dict[str, Any]]:
    """Extract state patches from agent output.

    Looks for fenced blocks:
    ```agent-lab-state
    {"key": "value"}
    ```

    Multiple blocks are merged in order.
    """
    pattern = r'```agent-lab-state\s*\n(.*?)```'
    matches = re.findall(pattern, output, re.DOTALL)

    if not matches:
        return None

    merged = {}
    for match in matches:
        try:
            patch = json.loads(match.strip())
            if isinstance(patch, dict):
                merged.update(patch)
        except json.JSONDecodeError:
            continue

    return merged if merged else None


def apply_patch(state: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Apply a patch to the state.

    - Dicts are recursively merged
    - Lists are replaced (not appended)
    - Scalars are replaced
    """
    result = deepcopy(state)
    for key, value in patch.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = apply_patch(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def format_state_for_prompt(state: Dict[str, Any]) -> str:
    """Format state as a prompt section for agents."""
    state_json = json.dumps(state, indent=2, ensure_ascii=False)
    return (
        "\n# Shared State\n"
        "Below is the current shared state. You can read it to understand "
        "what other agents have done.\n"
        "To update the state, include a fenced block in your output:\n"
        "```agent-lab-state\n"
        '{"key": "new_value"}\n'
        "```\n"
        f"\nCurrent state:\n```json\n{state_json}\n```"
    )
