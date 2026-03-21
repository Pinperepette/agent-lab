# Contribution Workflow

## Branch

```bash
git checkout -b feature/my-feature   # or fix/, chore/
```

Prefixes: `feature/`, `fix/`, `chore/`.

## Implement

- Type hints on all function signatures
- Python 3.9+ compatibility (no walrus operator assumptions below 3.9)
- Add tests for new functionality in `tests/test_*.py`

## Validate

```bash
pytest tests/ -v
python -c "import agent_lab"
```

No linter or typechecker is configured yet. CI only runs pytest.

## Commit

```
Imperative mood, <= 72 chars
```

Examples: "Add budget tracking to scheduler", "Fix rate limit retry logic".

## Pull Request

- Open PR against `main`
- CI runs `pytest tests/ -v --cov=agent_lab` on Python 3.9, 3.11, 3.12
- Never push directly to `main`
- Never run `git push --force`
- Never modify `.github/workflows/` without approval
