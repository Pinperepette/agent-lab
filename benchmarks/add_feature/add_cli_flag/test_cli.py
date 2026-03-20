"""Tests for CLI --format flag."""
import subprocess
import json


def run_cli(*args):
    result = subprocess.run(
        ["python", "cli.py"] + list(args),
        capture_output=True, text=True,
    )
    return result.stdout.strip(), result.returncode


def test_default_table():
    out, code = run_cli()
    assert code == 0
    assert "Name" in out
    assert "Alice" in out


def test_format_table():
    out, code = run_cli("--format", "table")
    assert code == 0
    assert "Name" in out
    assert "Score" in out


def test_format_json():
    out, code = run_cli("--format", "json")
    assert code == 0
    data = json.loads(out)
    assert isinstance(data, list)
    assert len(data) == 3
    assert data[0]["name"] == "Alice"


def test_format_csv():
    out, code = run_cli("--format", "csv")
    assert code == 0
    lines = out.strip().split("\n")
    assert "name" in lines[0].lower() or "Name" in lines[0]
    assert len(lines) == 4  # header + 3 rows


def test_sort_with_json():
    out, code = run_cli("--sort", "--format", "json")
    assert code == 0
    data = json.loads(out)
    scores = [d["score"] for d in data]
    assert scores == sorted(scores, reverse=True)


def test_sort_with_csv():
    out, code = run_cli("--sort", "--format", "csv")
    assert code == 0
    lines = out.strip().split("\n")
    assert len(lines) == 4
