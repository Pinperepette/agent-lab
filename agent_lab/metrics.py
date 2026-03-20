"""Quality metrics: measure what matters, not just log.

Tracks real performance data across runs:
- Iterations to goal
- Cost per task
- Agent success rates
- Convergence speed
- Model efficiency

Saved to .agent-lab-metrics/ for comparison and optimization.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


METRICS_DIR = ".agent-lab-metrics"


@dataclass
class RunMetrics:
    """Metrics for a single run."""
    run_id: str = ""
    team_name: str = ""
    strategy: str = ""
    started_at: str = ""

    # Convergence
    total_iterations: int = 0
    goals_met: bool = False
    stop_reason: str = ""

    # Cost
    total_tokens: int = 0
    total_duration: float = 0.0
    cost_units: float = 0.0

    # Agents
    total_agent_runs: int = 0
    agent_successes: int = 0
    agent_failures: int = 0
    total_retries: int = 0

    # Per-agent breakdown
    agent_stats: Dict[str, Dict] = field(default_factory=dict)

    # Model usage
    model_usage: Dict[str, Dict] = field(default_factory=dict)  # {model: {runs, tokens, cost}}

    def to_dict(self) -> Dict:
        return {
            "run_id": self.run_id,
            "team_name": self.team_name,
            "strategy": self.strategy,
            "started_at": self.started_at,
            "total_iterations": self.total_iterations,
            "goals_met": self.goals_met,
            "stop_reason": self.stop_reason,
            "total_tokens": self.total_tokens,
            "total_duration": round(self.total_duration, 1),
            "cost_units": round(self.cost_units, 2),
            "total_agent_runs": self.total_agent_runs,
            "agent_successes": self.agent_successes,
            "agent_failures": self.agent_failures,
            "success_rate": round(self.agent_successes / max(self.total_agent_runs, 1), 2),
            "total_retries": self.total_retries,
            "agent_stats": self.agent_stats,
            "model_usage": self.model_usage,
        }


class MetricsCollector:
    """Collects metrics during a run."""

    def __init__(self, team_name: str, strategy: str, run_id: str = ""):
        self.metrics = RunMetrics(
            run_id=run_id or datetime.now().strftime("%Y%m%d_%H%M%S"),
            team_name=team_name,
            strategy=strategy,
            started_at=datetime.now().isoformat(),
        )
        self._start_time = time.time()

    def record_agent_run(
        self,
        agent_name: str,
        model: str,
        success: bool,
        duration: float,
        token_count: int = 0,
        retry_count: int = 0,
    ):
        """Record an agent execution."""
        self.metrics.total_agent_runs += 1
        if success:
            self.metrics.agent_successes += 1
        else:
            self.metrics.agent_failures += 1
        self.metrics.total_tokens += token_count
        self.metrics.total_retries += retry_count

        # Per-agent stats
        if agent_name not in self.metrics.agent_stats:
            self.metrics.agent_stats[agent_name] = {
                "runs": 0, "successes": 0, "failures": 0,
                "total_duration": 0, "total_tokens": 0,
                "model": model,
            }
        stats = self.metrics.agent_stats[agent_name]
        stats["runs"] += 1
        if success:
            stats["successes"] += 1
        else:
            stats["failures"] += 1
        stats["total_duration"] += duration
        stats["total_tokens"] += token_count

        # Model usage
        if model not in self.metrics.model_usage:
            self.metrics.model_usage[model] = {
                "runs": 0, "tokens": 0, "cost_units": 0,
            }
        mu = self.metrics.model_usage[model]
        mu["runs"] += 1
        mu["tokens"] += token_count
        cost_per_k = {"haiku": 1, "sonnet": 5, "opus": 25}.get(model, 5)
        mu["cost_units"] += (token_count / 1000) * cost_per_k
        self.metrics.cost_units += (token_count / 1000) * cost_per_k

    def record_iteration(self):
        """Record an iteration completion."""
        self.metrics.total_iterations += 1

    def record_finish(self, goals_met: bool, stop_reason: str):
        """Record run completion."""
        self.metrics.goals_met = goals_met
        self.metrics.stop_reason = stop_reason
        self.metrics.total_duration = time.time() - self._start_time

    def save(self, work_dir: str = "."):
        """Save metrics to disk."""
        metrics_dir = Path(work_dir) / METRICS_DIR
        metrics_dir.mkdir(exist_ok=True)

        path = metrics_dir / f"{self.metrics.run_id}.json"
        path.write_text(json.dumps(self.metrics.to_dict(), indent=2, ensure_ascii=False))
        return str(path)

    def summary_text(self) -> str:
        """Generate a human-readable summary."""
        m = self.metrics
        lines = [
            f"Run: {m.run_id} ({m.team_name}, {m.strategy})",
            f"Result: {'GOALS MET' if m.goals_met else 'INCOMPLETE'} — {m.stop_reason}",
            f"Iterations: {m.total_iterations}",
            f"Agents: {m.agent_successes}/{m.total_agent_runs} succeeded "
            f"({m.agent_failures} failed, {m.total_retries} retries)",
            f"Tokens: ~{m.total_tokens:,} | Cost: {m.cost_units:.1f} units",
            f"Duration: {m.total_duration:.1f}s",
        ]

        if m.agent_stats:
            lines.append("\nPer-agent:")
            for name, stats in sorted(m.agent_stats.items()):
                rate = stats["successes"] / max(stats["runs"], 1)
                lines.append(
                    f"  {name}: {stats['runs']} runs, "
                    f"{rate:.0%} success, "
                    f"~{stats['total_tokens']} tok, "
                    f"{stats['total_duration']:.1f}s"
                )

        if m.model_usage:
            lines.append("\nPer-model:")
            for model, mu in sorted(m.model_usage.items()):
                lines.append(
                    f"  {model}: {mu['runs']} runs, "
                    f"~{mu['tokens']} tok, "
                    f"{mu['cost_units']:.1f} cost"
                )

        return "\n".join(lines)


def load_metrics(work_dir: str = ".") -> List[Dict]:
    """Load all saved metrics, newest first."""
    metrics_dir = Path(work_dir) / METRICS_DIR
    if not metrics_dir.exists():
        return []

    runs = []
    for f in sorted(metrics_dir.glob("*.json"), reverse=True):
        try:
            runs.append(json.loads(f.read_text()))
        except Exception:
            continue
    return runs


def compare_runs(runs: List[Dict]) -> str:
    """Compare multiple runs and generate insights."""
    if not runs:
        return "No runs to compare"

    lines = [f"Comparing {len(runs)} runs:\n"]

    # Sort by success
    successful = [r for r in runs if r.get("goals_met")]
    failed = [r for r in runs if not r.get("goals_met")]

    lines.append(f"Success rate: {len(successful)}/{len(runs)} ({len(successful)/len(runs):.0%})")

    if successful:
        avg_iter = sum(r["total_iterations"] for r in successful) / len(successful)
        avg_cost = sum(r["cost_units"] for r in successful) / len(successful)
        avg_time = sum(r["total_duration"] for r in successful) / len(successful)
        lines.append(f"\nSuccessful runs avg:")
        lines.append(f"  Iterations: {avg_iter:.1f}")
        lines.append(f"  Cost: {avg_cost:.1f} units")
        lines.append(f"  Duration: {avg_time:.1f}s")

    # Find best/worst agents
    agent_success_rates = {}
    for r in runs:
        for name, stats in r.get("agent_stats", {}).items():
            if name not in agent_success_rates:
                agent_success_rates[name] = {"runs": 0, "successes": 0}
            agent_success_rates[name]["runs"] += stats["runs"]
            agent_success_rates[name]["successes"] += stats["successes"]

    if agent_success_rates:
        lines.append("\nAgent reliability:")
        for name, stats in sorted(
            agent_success_rates.items(),
            key=lambda x: x[1]["successes"] / max(x[1]["runs"], 1),
        ):
            rate = stats["successes"] / max(stats["runs"], 1)
            lines.append(f"  {name}: {rate:.0%} ({stats['runs']} total runs)")

    return "\n".join(lines)
