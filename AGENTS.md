# AGENTS.md

| Item | Value |
|------|-------|
| Stack | Python 3.9+, Click (CLI), FastAPI (optional web UI) |
| Build | `pip install -e .` |
| Test | `pytest tests/ -v` |
| Lint | not configured |
| Dev | `agent-lab run examples/simple.yaml` |

## Commands

```bash
pip install -e .              # Install (core)
pip install -e ".[dev]"       # Install with test deps
pip install -e ".[web]"       # Install with web UI deps
pytest tests/ -v              # Run tests
pytest tests/ -v --cov=agent_lab --cov-report=term-missing  # Tests with coverage
```

## Project Structure

```
agent_lab/              # Main package (CLI, runtime, runner, scheduler, memory, validation, tracing)
  web/                  # FastAPI web UI (app, API models, async runner, static assets)
benchmarks/             # Performance benchmarks
examples/               # YAML config examples (simple, parallel, orchestrated, etc.)
tests/                  # Pytest test suite
```

Discover modules: `ls agent_lab/*.py`

## Code Style

- Python 3.9+ (no walrus operator assumptions below 3.9)
- Type hints on all function signatures
- Pydantic or dataclasses for structured data
- Click for CLI commands

```python
# Example: CLI command pattern
@click.command()
@click.argument("config_path", type=click.Path(exists=True))
@click.option("--verbose", "-v", is_flag=True)
def run(config_path: str, verbose: bool) -> None:
    """Run an agent team from a YAML config."""
    ...
```

## Testing

- Framework: `pytest`
- Convention: `tests/test_*.py`, class-based organization with `test_*` methods
- CI runs on Python 3.9, 3.11, 3.12

## Git Workflow

- Branch: `feature/`, `fix/`, `chore/` prefixes
- Commits: imperative mood, <= 72 chars
- Agent-created branches: `agent-lab/team/{agent-name}`

## Forbidden Patterns

| WRONG | CORRECT | Why |
|-------|---------|-----|
| `import unittest` | `import pytest` | Project uses pytest exclusively |
| `from typing import Optional` | `X \| None` (3.10+) or `Optional[X]` (3.9) | Modern union syntax is idiomatic |
| `print(...)` for user output | `from rich import print` or `click.echo(...)` | Rich/Click handle terminal formatting |
| `os.path.join(...)` | `pathlib.Path(...)` | Pathlib is idiomatic modern Python |
| `json.loads(yaml_content)` | `yaml.safe_load(...)` | Configs are YAML, not JSON |

## Boundaries

- Never push directly to `main`
- Never run `git push --force`
- Never modify `.github/workflows/` without approval
- Never add runtime dependencies without checking `pyproject.toml` for existing alternatives
- Never delete or skip tests
- Never hardcode API keys or secrets

## Verification

After every change:
1. `pytest tests/ -v` (all pass)
2. Verify no broken imports: `python -c "import agent_lab"`
