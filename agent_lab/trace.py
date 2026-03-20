"""Execution trace for debugging and replay.

Records every step of an execution: prompts, contexts, outputs,
state patches, tool calls, and timing. Saved as JSONL for streaming
writes and easy replay.
"""

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


TRACE_DIR = ".agent-lab-traces"


@dataclass
class TraceEntry:
    """A single trace entry."""
    timestamp: float
    type: str  # "agent_start", "agent_done", "state_patch", "tool_call", "tool_result", "verify", "review", "info"
    agent: Optional[str] = None
    data: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict:
        d = {
            "timestamp": self.timestamp,
            "type": self.type,
        }
        if self.agent:
            d["agent"] = self.agent
        if self.data:
            d["data"] = self.data
        return d


class ExecutionTrace:
    """Records and persists execution trace."""

    def __init__(self, team_name: str, work_dir: str = "."):
        self.team_name = team_name
        self.run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.work_dir = work_dir
        self.entries: List[TraceEntry] = []
        self._file = None
        self._start_time = time.time()

        # Ensure trace directory exists
        trace_dir = Path(work_dir) / TRACE_DIR
        trace_dir.mkdir(exist_ok=True)
        self._trace_path = trace_dir / f"{self.run_id}.jsonl"

        # Write header
        self._append({
            "type": "trace_header",
            "team_name": team_name,
            "run_id": self.run_id,
            "started_at": datetime.now().isoformat(),
        })

    def _append(self, data: Dict):
        """Append a JSON line to the trace file."""
        with open(self._trace_path, "a") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")

    def record(
        self,
        type: str,
        agent: Optional[str] = None,
        **data,
    ):
        """Record a trace entry."""
        entry = TraceEntry(
            timestamp=time.time(),
            type=type,
            agent=agent,
            data=data if data else None,
        )
        self.entries.append(entry)
        self._append(entry.to_dict())

    def record_agent_start(
        self,
        agent_name: str,
        prompt: str,
        system_prompt: str,
        model: str,
        context: Optional[Dict[str, str]] = None,
    ):
        """Record the start of an agent execution with full inputs."""
        self.record(
            "agent_start",
            agent=agent_name,
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            context_keys=list(context.keys()) if context else [],
            # Don't store full context to save space — it's in previous agent_done entries
        )

    def record_agent_done(
        self,
        agent_name: str,
        output: str,
        exit_code: int,
        duration: float,
        retry_count: int = 0,
        token_count: Optional[int] = None,
    ):
        """Record agent completion with full output."""
        self.record(
            "agent_done",
            agent=agent_name,
            output=output,
            exit_code=exit_code,
            duration=duration,
            retry_count=retry_count,
            token_count=token_count,
        )

    def record_state_patch(self, agent_name: str, patch: Dict[str, Any], state_after: Dict[str, Any]):
        """Record a state mutation."""
        self.record(
            "state_patch",
            agent=agent_name,
            patch=patch,
            state_after=state_after,
        )

    def record_tool_call(self, agent_name: str, tool_name: str, args: Optional[Dict] = None):
        """Record a tool invocation."""
        self.record(
            "tool_call",
            agent=agent_name,
            tool_name=tool_name,
            args=args,
        )

    def record_tool_result(self, agent_name: str, tool_name: str, exit_code: int, stdout: str, duration: float):
        """Record tool result."""
        self.record(
            "tool_result",
            agent=agent_name,
            tool_name=tool_name,
            exit_code=exit_code,
            stdout=stdout[:2000],  # Truncate to save space
            duration=duration,
        )

    def record_review(self, agent_name: str, reviewer: str, verdict: str, loop: int):
        """Record a review verdict."""
        self.record(
            "review",
            agent=agent_name,
            reviewer=reviewer,
            verdict=verdict,
            loop=loop,
        )

    def record_verify(self, agent_name: str, command: str, exit_code: int, attempt: int):
        """Record a verification attempt."""
        self.record(
            "verify",
            agent=agent_name,
            command=command,
            exit_code=exit_code,
            attempt=attempt,
        )

    def record_budget(self, budget_summary: Dict):
        """Record budget state."""
        self.record("budget", **budget_summary)

    def finalize(self):
        """Write trace footer."""
        self._append({
            "type": "trace_footer",
            "total_entries": len(self.entries),
            "total_duration": time.time() - self._start_time,
            "finished_at": datetime.now().isoformat(),
        })

    @property
    def path(self) -> str:
        return str(self._trace_path)


def load_trace(path: str) -> List[Dict]:
    """Load a trace file and return all entries."""
    entries = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return entries


def print_trace_summary(entries: List[Dict]):
    """Print a human-readable summary of a trace."""
    header = next((e for e in entries if e.get("type") == "trace_header"), None)
    footer = next((e for e in entries if e.get("type") == "trace_footer"), None)

    if header:
        print(f"Team: {header.get('team_name', '?')}")
        print(f"Run ID: {header.get('run_id', '?')}")
        print(f"Started: {header.get('started_at', '?')}")
        print()

    agents_seen = {}
    for entry in entries:
        etype = entry.get("type")
        agent = entry.get("agent", "")
        data = entry.get("data", {})

        if etype == "agent_start":
            model = data.get("model", "?")
            print(f"  > {agent} ({model}) started")
            agents_seen[agent] = entry.get("timestamp", 0)

        elif etype == "agent_done":
            exit_code = data.get("exit_code", "?")
            duration = data.get("duration", 0)
            tokens = data.get("token_count", "?")
            retries = data.get("retry_count", 0)
            status = "OK" if exit_code == 0 else "FAIL"
            retry_str = f" (retries: {retries})" if retries else ""
            print(f"  < {agent} {status} {duration:.1f}s ~{tokens}tok{retry_str}")

            # Show first 3 lines of output
            output = data.get("output", "")
            if output:
                for line in output.split("\n")[:3]:
                    print(f"    | {line[:100]}")
                lines = output.count("\n") + 1
                if lines > 3:
                    print(f"    | ... ({lines - 3} more lines)")

        elif etype == "state_patch":
            patch = data.get("patch", {})
            print(f"  ~ {agent} updated state: {list(patch.keys())}")

        elif etype == "review":
            reviewer = data.get("reviewer", "?")
            verdict = data.get("verdict", "?")
            loop = data.get("loop", "?")
            print(f"  R {agent} reviewed by {reviewer}: {verdict} (loop {loop})")

        elif etype == "verify":
            cmd = data.get("command", "?")
            exit_code = data.get("exit_code", "?")
            attempt = data.get("attempt", "?")
            status = "PASS" if exit_code == 0 else "FAIL"
            print(f"  V {agent} verify: {status} (attempt {attempt})")

        elif etype == "tool_call":
            tool = data.get("tool_name", "?")
            print(f"  T {agent} called tool: {tool}")

    print()
    if footer:
        print(f"Total: {footer.get('total_entries', '?')} entries, {footer.get('total_duration', 0):.1f}s")
        print(f"Finished: {footer.get('finished_at', '?')}")


def replay_trace_step_by_step(entries: List[Dict]):
    """Interactive step-by-step replay of a trace."""
    print_entries = [
        e for e in entries
        if e.get("type") not in ("trace_header", "trace_footer")
    ]

    print(f"Trace has {len(print_entries)} steps. Press Enter to advance, 'q' to quit, 's' to skip to end.\n")

    for i, entry in enumerate(print_entries):
        etype = entry.get("type", "?")
        agent = entry.get("agent", "")
        data = entry.get("data", {})
        ts = entry.get("timestamp", 0)

        print(f"[{i+1}/{len(print_entries)}] {etype}", end="")
        if agent:
            print(f" ({agent})", end="")
        print()

        if etype == "agent_start":
            model = data.get("model", "?")
            print(f"  Model: {model}")
            prompt = data.get("prompt", "")
            if prompt:
                preview = prompt[:200].replace("\n", " ")
                print(f"  Prompt: {preview}...")

        elif etype == "agent_done":
            exit_code = data.get("exit_code", "?")
            duration = data.get("duration", 0)
            print(f"  Exit: {exit_code}, Duration: {duration:.1f}s")
            output = data.get("output", "")
            if output:
                for line in output.split("\n")[:5]:
                    print(f"  | {line[:120]}")

        elif etype == "state_patch":
            patch = data.get("patch", {})
            print(f"  Patch: {json.dumps(patch, indent=2)[:300]}")
            state = data.get("state_after", {})
            print(f"  State after: {json.dumps(state, indent=2)[:300]}")

        elif etype == "review":
            print(f"  Reviewer: {data.get('reviewer')}, Verdict: {data.get('verdict')}, Loop: {data.get('loop')}")

        elif etype == "verify":
            print(f"  Command: {data.get('command')}, Exit: {data.get('exit_code')}, Attempt: {data.get('attempt')}")

        print()

        try:
            user_input = input("  [Enter=next, q=quit, s=summary] ").strip().lower()
            if user_input == "q":
                break
            if user_input == "s":
                print("\n--- Summary ---\n")
                print_trace_summary(entries)
                break
        except (EOFError, KeyboardInterrupt):
            break
