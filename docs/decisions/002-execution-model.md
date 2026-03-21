# ADR-002: Wave-Based Parallelism via Claude CLI Subprocesses

**Date**: 2026-03-19
**Status**: Accepted

## Context

Agents need to run in parallel when their dependencies are satisfied, but code-mode
agents sharing a working directory would cause file conflicts. The project wraps
Claude Code (the `claude` CLI) rather than calling the Anthropic API directly.

## Decision

Use topological sort (Kahn's algorithm) to group agents into dependency waves.
Within each wave, run agents in parallel via `ThreadPoolExecutor`, each as a
`subprocess.run` call to the `claude` CLI. Parallel code-mode agents in the same
wave get isolated git branches, merged after the wave completes.

## Consequences

- Subprocess model is simple but means no streaming, no async I/O, no shared memory between agents
- Git branch isolation prevents file conflicts but adds merge overhead; smart merge (AI-assisted) handles conflicts
- Thread-based parallelism is bounded by wave size, not a configurable pool
- The adaptive runtime (`runtime.py`) adds a control loop on top for goal-driven iteration
- Tightly coupled to the `claude` CLI; supporting other LLM providers would require a new backend
