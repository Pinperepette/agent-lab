# Conventions

Project-specific conventions for agent-lab. For Python language-level standards,
see [PEP 8](https://peps.python.org/pep-0008/).

## File Organization

- Source: `agent_lab/` (flat module layout, one file per concern)
- Web UI: `agent_lab/web/` (FastAPI app, API models, async runner, static assets)
- Tests: `tests/test_*.py` (one test file per module, class-based organization)
- Examples: `examples/*.yaml` (one YAML per execution pattern)

## Naming

- Modules: lowercase, underscore-separated (`smart_merge.py`, `api_models.py`)
- Classes: PascalCase (`AgentDef`, `PipelineConfig`, `AgentResult`, `RunMetrics`)
- Functions: lowercase with underscores, prefixed with `_` when internal to a module

## Data Models

- Use Pydantic or `@dataclass` for structured data (not plain dicts)
- YAML configs deserialize through `load_team()` in `models.py`
- Agent output is always a plain string (stdout from subprocess)

## Error Handling

- Subprocess failures: catch `subprocess.TimeoutExpired` and non-zero exit codes
- Rate limits: detect keywords in output ("rate limit", "429", "overloaded"), retry with backoff
- Validation failures: collect all failures (no short-circuit), return `ValidationResult`

## Patterns to Avoid

| Avoid | Use instead | Why |
|-------|-------------|-----|
| `import unittest` | `import pytest` | Project uses pytest exclusively |
| `print(...)` for user output | `rich.print` or `click.echo` | Rich/Click handle formatting |
| `os.path.join(...)` | `pathlib.Path(...)` | Pathlib is idiomatic |
| `json.loads()` for configs | `yaml.safe_load()` | Configs are YAML |
| Raw `subprocess.run` for agents | `run_agent()` from `runner.py` | Handles retry, cache, validation |
