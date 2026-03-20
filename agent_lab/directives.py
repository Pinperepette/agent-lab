"""Dynamic dependency directives parsed from agent output."""

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class AgentDirective:
    """A directive parsed from agent output to activate dynamic agents."""
    activate: List[str] = field(default_factory=list)
    context: Dict[str, str] = field(default_factory=dict)


def parse_directives(output: str) -> Optional[AgentDirective]:
    """Parse agent-lab directives from agent output.

    Looks for HTML comments like:
    <!-- agent-lab:next {"activate": ["agent-name"], "context": {"key": "value"}} -->
    """
    pattern = r'<!--\s*agent-lab:next\s+({.*?})\s*-->'
    matches = re.findall(pattern, output, re.DOTALL)

    if not matches:
        return None

    # Merge all directives found
    all_activate = []
    all_context = {}

    for match in matches:
        try:
            data = json.loads(match)
            activate = data.get("activate", [])
            if isinstance(activate, str):
                activate = [activate]
            all_activate.extend(activate)
            all_context.update(data.get("context", {}))
        except json.JSONDecodeError:
            continue

    if not all_activate:
        return None

    return AgentDirective(
        activate=list(set(all_activate)),  # deduplicate
        context=all_context,
    )
