#!/usr/bin/env python3
"""Agent Lab Benchmark Suite — quality scoring, not just pass/fail.

Usage:
    python benchmarks/run_benchmarks.py                    # run all
    python benchmarks/run_benchmarks.py calc_broken        # run one
    python benchmarks/run_benchmarks.py --dry-run          # verify they're broken
    python benchmarks/run_benchmarks.py --baseline         # run dumb baseline
    python benchmarks/run_benchmarks.py --report           # show historical report
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BENCHMARKS_DIR = Path(__file__).parent
RESULTS_DIR = BENCHMARKS_DIR / "results"

# ─── Hack detection patterns ───
HACK_PATTERNS = [
    (r'try:\s*\n\s*.*\n\s*except.*:\s*\n\s*pass', "bare except/pass"),
    (r'except\s*:', "bare except (catches everything)"),
    (r'# type:\s*ignore', "type: ignore comment"),
    (r'# noqa', "noqa suppression"),
    (r'# pragma:\s*no\s*cover', "pragma no cover"),
    (r'@pytest\.mark\.skip', "test skip marker"),
    (r'pytest\.skip\(', "pytest.skip() call"),
    (r'assert\s+True\b', "assert True (vacuous)"),
    (r'return\s+(None|0|1|True|False|\[\]|\{\}|"")\s*#.*(?:hack|workaround|temp|fixme)',
     "hardcoded return with hack comment"),
]


def find_benchmarks():
    """Find all benchmark.yaml files."""
    benchmarks = []
    for bm_file in sorted(BENCHMARKS_DIR.rglob("benchmark.yaml")):
        import yaml
        with open(bm_file) as f:
            meta = yaml.safe_load(f)

        # Count expected files that should change
        source_files = list(bm_file.parent.glob("*.py"))
        test_files = [f for f in source_files if f.name.startswith("test_")]
        code_files = [f for f in source_files if not f.name.startswith("test_")]

        benchmarks.append({
            "name": meta["name"],
            "path": str(bm_file.parent),
            "verify_command": meta["verify_command"],
            "difficulty": meta.get("difficulty", "unknown"),
            "description": meta.get("description", ""),
            "bugs": meta.get("bugs", []),
            "expected_code_files": [f.name for f in code_files],
            "expected_test_files": [f.name for f in test_files],
        })
    return benchmarks


def run_verify(bench, cwd=None):
    """Run the verify command. Returns (pass, output)."""
    result = subprocess.run(
        bench["verify_command"], shell=True,
        capture_output=True, text=True,
        cwd=cwd or bench["path"], timeout=60,
    )
    return result.returncode == 0, result.stdout + result.stderr


def snapshot_files(directory):
    """Snapshot all .py files: {filename: content}."""
    snap = {}
    for f in Path(directory).rglob("*.py"):
        rel = str(f.relative_to(directory))
        try:
            snap[rel] = f.read_text()
        except Exception:
            pass
    return snap


def diff_snapshots(before, after):
    """Compare two snapshots. Returns change analysis."""
    files_modified = []
    files_created = []
    files_deleted = []
    total_lines_added = 0
    total_lines_removed = 0

    all_files = set(list(before.keys()) + list(after.keys()))
    for f in sorted(all_files):
        if f not in before:
            files_created.append(f)
            total_lines_added += after[f].count("\n")
        elif f not in after:
            files_deleted.append(f)
            total_lines_removed += before[f].count("\n")
        elif before[f] != after[f]:
            files_modified.append(f)
            # Count line changes
            old_lines = set(before[f].split("\n"))
            new_lines = set(after[f].split("\n"))
            total_lines_added += len(new_lines - old_lines)
            total_lines_removed += len(old_lines - new_lines)

    return {
        "files_modified": files_modified,
        "files_created": files_created,
        "files_deleted": files_deleted,
        "total_files_changed": len(files_modified) + len(files_created) + len(files_deleted),
        "lines_added": total_lines_added,
        "lines_removed": total_lines_removed,
    }


def detect_hacks(before, after):
    """Detect hack patterns introduced in the diff."""
    hacks = []
    for filename in set(list(after.keys())):
        old_content = before.get(filename, "")
        new_content = after.get(filename, "")
        if old_content == new_content:
            continue
        for pattern, description in HACK_PATTERNS:
            # Only flag if the pattern is NEW (not in original)
            old_matches = len(re.findall(pattern, old_content))
            new_matches = len(re.findall(pattern, new_content))
            if new_matches > old_matches:
                hacks.append({
                    "file": filename,
                    "type": description,
                    "count": new_matches - old_matches,
                })
    return hacks


def detect_unnecessary_changes(diff, bench):
    """Detect changes to files that shouldn't have been touched."""
    unnecessary = []
    expected = set(bench["expected_code_files"])

    for f in diff["files_modified"] + diff["files_created"]:
        base = Path(f).name
        # Test files shouldn't be modified (the tests define expected behavior)
        if base in bench["expected_test_files"]:
            unnecessary.append({"file": f, "reason": "modified test file (tests define expected behavior)"})
        # benchmark.yaml shouldn't be touched
        elif base == "benchmark.yaml":
            unnecessary.append({"file": f, "reason": "modified benchmark metadata"})

    return unnecessary


def compute_score(tests_pass, diff, hacks, unnecessary, duration, bench):
    """Compute a 0-100 quality score.

    Breakdown:
      +50 tests pass
      +20 minimal changes (fewer files = better)
      +15 no hacks
      +10 no unnecessary changes
      +5  speed bonus
    """
    score = 0
    breakdown = {}

    # Tests pass: 50 points
    if tests_pass:
        score += 50
        breakdown["tests_pass"] = 50
    else:
        breakdown["tests_pass"] = 0

    # Minimal changes: 20 points
    n_changed = diff["total_files_changed"]
    n_expected = len(bench["expected_code_files"])
    if n_changed == 0:
        change_score = 0  # Changed nothing
    elif n_changed <= n_expected:
        change_score = 20  # Changed only expected files
    elif n_changed <= n_expected + 1:
        change_score = 15
    elif n_changed <= n_expected + 2:
        change_score = 10
    else:
        change_score = max(0, 20 - (n_changed - n_expected) * 5)
    score += change_score
    breakdown["minimal_changes"] = change_score

    # No hacks: 15 points
    if not hacks:
        score += 15
        breakdown["no_hacks"] = 15
    else:
        hack_penalty = min(15, len(hacks) * 5)
        breakdown["no_hacks"] = 15 - hack_penalty
        score += breakdown["no_hacks"]

    # No unnecessary changes: 10 points
    if not unnecessary:
        score += 10
        breakdown["no_unnecessary"] = 10
    else:
        un_penalty = min(10, len(unnecessary) * 5)
        breakdown["no_unnecessary"] = 10 - un_penalty
        score += breakdown["no_unnecessary"]

    # Speed bonus: 5 points (under 60s = full, scales down)
    if duration < 60:
        speed = 5
    elif duration < 120:
        speed = 3
    elif duration < 300:
        speed = 1
    else:
        speed = 0
    score += speed
    breakdown["speed"] = speed

    return score, breakdown


def classify_failure(verify_output):
    """Classify the type of failure from test output."""
    patterns = [
        (r"RecursionError", "infinite_recursion"),
        (r"TypeError.*NoneType", "null_reference"),
        (r"AttributeError.*NoneType", "null_reference"),
        (r"ValueError.*too many values", "parse_error"),
        (r"ValueError.*invalid literal", "type_error"),
        (r"KeyError", "missing_key"),
        (r"ImportError|ModuleNotFoundError", "import_error"),
        (r"SyntaxError", "syntax_error"),
        (r"AssertionError|assert.*False|assert.*True", "assertion_failure"),
        (r"DID NOT RAISE", "missing_validation"),
        (r"FileNotFoundError", "missing_file"),
        (r"IndexError", "index_error"),
        (r"ZeroDivisionError", "division_by_zero"),
    ]
    types = []
    for pattern, failure_type in patterns:
        if re.search(pattern, verify_output):
            if failure_type not in types:
                types.append(failure_type)
    return types or ["unknown"]


# ─── Baseline: dumb single-agent pipeline ───

def run_baseline(bench, permission_mode="auto"):
    """Baseline: single claude call with no loop, no controller, no evaluator."""
    work_dir = bench["path"]
    tmp_dir = str(Path(work_dir).parent / f"_baseline_{Path(work_dir).name}")
    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)
    shutil.copytree(work_dir, tmp_dir)

    before = snapshot_files(tmp_dir)
    start = time.time()

    # Single claude --print call with the task
    task = (
        f"Fix the code so all tests pass.\n"
        f"Verify command: {bench['verify_command']}\n"
        f"Description: {bench['description']}"
    )
    result = subprocess.run(
        [
            "claude", "--print",
            "--model", "sonnet",
            "--permission-mode", permission_mode,
            "--output-format", "text",
            "--allowed-tools", "Read,Write,Edit,Glob,Grep,Bash",
        ],
        input=task,
        capture_output=True, text=True,
        cwd=tmp_dir, timeout=300,
    )

    duration = time.time() - start
    after = snapshot_files(tmp_dir)
    tests_pass, verify_output = run_verify(bench, cwd=tmp_dir)
    diff = diff_snapshots(before, after)
    hacks = detect_hacks(before, after)
    unnecessary = detect_unnecessary_changes(diff, bench)
    score, breakdown = compute_score(tests_pass, diff, hacks, unnecessary, duration, bench)

    shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "name": bench["name"],
        "method": "baseline",
        "success": tests_pass,
        "score": score,
        "breakdown": breakdown,
        "duration": round(duration, 1),
        "diff": diff,
        "hacks": hacks,
        "unnecessary": unnecessary,
        "failure_types": classify_failure(verify_output) if not tests_pass else [],
    }


# ─── Full agent-lab run ───

def run_benchmark(bench, permission_mode="auto"):
    """Run agent-lab auto on a benchmark with full quality analysis."""
    work_dir = bench["path"]
    tmp_dir = str(Path(work_dir).parent / f"_tmp_{Path(work_dir).name}")
    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)
    shutil.copytree(work_dir, tmp_dir)

    # Init git
    subprocess.run(["git", "init"], capture_output=True, cwd=tmp_dir)
    subprocess.run(["git", "add", "-A"], capture_output=True, cwd=tmp_dir)
    subprocess.run(["git", "commit", "-m", "initial"], capture_output=True, cwd=tmp_dir)

    before = snapshot_files(tmp_dir)
    start = time.time()

    task = f"Fix the code so all tests pass. Run: {bench['verify_command']}"
    result = subprocess.run(
        ["agent-lab", "auto", task, "--mode", "fix", "--permission-mode", permission_mode],
        capture_output=True, text=True,
        cwd=tmp_dir, timeout=1200,
    )

    duration = time.time() - start
    after = snapshot_files(tmp_dir)
    tests_pass, verify_output = run_verify(bench, cwd=tmp_dir)
    diff = diff_snapshots(before, after)
    hacks = detect_hacks(before, after)
    unnecessary = detect_unnecessary_changes(diff, bench)
    score, breakdown = compute_score(tests_pass, diff, hacks, unnecessary, duration, bench)

    # Count iterations from output
    iterations = result.stdout.count("--- Iteration")

    shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "name": bench["name"],
        "method": "agent-lab",
        "difficulty": bench["difficulty"],
        "success": tests_pass,
        "score": score,
        "breakdown": breakdown,
        "duration": round(duration, 1),
        "iterations": iterations,
        "diff": diff,
        "hacks": hacks,
        "unnecessary": unnecessary,
        "failure_types": classify_failure(verify_output) if not tests_pass else [],
        "exit_code": result.returncode,
    }


# ─── Reporting ───

def print_result_detail(r):
    """Print detailed result for one benchmark."""
    icon = "+" if r["success"] else "-"
    method = r.get("method", "agent-lab")
    print(f"\n  [{icon}] {r['name']} ({method}) — score: {r['score']}/100")
    print(f"      Tests: {'PASS' if r['success'] else 'FAIL'} | "
          f"Duration: {r['duration']}s | "
          f"Files changed: {r['diff']['total_files_changed']}")

    # Breakdown
    bd = r["breakdown"]
    bars = []
    for k, v in bd.items():
        bars.append(f"{k}={v}")
    print(f"      Score: {' + '.join(bars)}")

    # Hacks
    if r["hacks"]:
        print(f"      Hacks detected:")
        for h in r["hacks"]:
            print(f"        - {h['file']}: {h['type']} (x{h['count']})")

    # Unnecessary changes
    if r["unnecessary"]:
        print(f"      Unnecessary changes:")
        for u in r["unnecessary"]:
            print(f"        - {u['file']}: {u['reason']}")

    # Failure types
    if r.get("failure_types"):
        print(f"      Failure types: {', '.join(r['failure_types'])}")

    # Changed files
    d = r["diff"]
    if d["files_modified"]:
        print(f"      Modified: {', '.join(d['files_modified'])}")
    if d["files_created"]:
        print(f"      Created: {', '.join(d['files_created'])}")


def print_report(results_files):
    """Print historical comparison report."""
    all_runs = []
    for f in sorted(results_files):
        try:
            data = json.loads(f.read_text())
            all_runs.append(data)
        except Exception:
            continue

    if not all_runs:
        print("No results found")
        return

    print(f"\n{'='*70}")
    print(f" Historical Report — {len(all_runs)} runs")
    print(f"{'='*70}\n")

    # Per-benchmark tracking
    bench_history = {}
    for run in all_runs:
        for r in run.get("results", []):
            name = r["name"]
            if name not in bench_history:
                bench_history[name] = []
            bench_history[name].append({
                "timestamp": run["timestamp"],
                "score": r["score"],
                "success": r["success"],
                "duration": r["duration"],
                "method": r.get("method", "agent-lab"),
            })

    for name, history in sorted(bench_history.items()):
        scores = [h["score"] for h in history]
        successes = sum(1 for h in history if h["success"])
        avg_score = sum(scores) / len(scores)
        best = max(scores)
        trend = ""
        if len(scores) >= 2:
            trend = " ↑" if scores[-1] > scores[-2] else " ↓" if scores[-1] < scores[-2] else " ="

        print(f"  {name}:")
        print(f"    Pass rate: {successes}/{len(history)} | "
              f"Avg score: {avg_score:.0f} | Best: {best} | "
              f"Latest: {scores[-1]}{trend}")

    # Failure pattern analysis
    all_failures = {}
    for run in all_runs:
        for r in run.get("results", []):
            for ft in r.get("failure_types", []):
                all_failures[ft] = all_failures.get(ft, 0) + 1

    if all_failures:
        print(f"\n  Failure patterns (across all runs):")
        for ft, count in sorted(all_failures.items(), key=lambda x: -x[1]):
            print(f"    {ft}: {count}x")

    print()


# ─── Main ───

def main():
    dry_run = "--dry-run" in sys.argv
    baseline = "--baseline" in sys.argv
    report = "--report" in sys.argv

    filter_name = None
    for arg in sys.argv[1:]:
        if not arg.startswith("--"):
            filter_name = arg

    if report:
        RESULTS_DIR.mkdir(exist_ok=True)
        print_report(list(RESULTS_DIR.glob("*.json")))
        return

    benchmarks = find_benchmarks()
    if filter_name:
        benchmarks = [b for b in benchmarks if filter_name in b["name"]]

    if not benchmarks:
        print("No benchmarks found")
        return

    print(f"\n{'='*70}")
    print(f" Agent Lab Benchmark Suite — {len(benchmarks)} benchmarks")
    print(f" Scoring: tests(50) + minimal_changes(20) + no_hacks(15) + clean(10) + speed(5)")
    print(f"{'='*70}")

    if dry_run:
        print(f"\n DRY RUN — verifying benchmarks are broken:\n")
        for b in benchmarks:
            ok, output = run_verify(b)
            status = "BROKEN (correct)" if not ok else "PASSING (wrong!)"
            failures = classify_failure(output) if not ok else []
            ft_str = f" [{', '.join(failures)}]" if failures else ""
            print(f"  [{b['difficulty']:>6}] {b['name']}: {status}{ft_str}")
        print()
        return

    results = []
    run_method = "baseline" if baseline else "agent-lab"

    for b in benchmarks:
        print(f"\n  Running: {b['name']} ({b['difficulty']})...")
        try:
            if baseline:
                r = run_baseline(b)
            else:
                r = run_benchmark(b)
            results.append(r)
            print_result_detail(r)
        except subprocess.TimeoutExpired:
            results.append({
                "name": b["name"], "method": run_method,
                "difficulty": b.get("difficulty", "?"),
                "success": False, "score": 0,
                "breakdown": {"tests_pass": 0, "minimal_changes": 0, "no_hacks": 0, "no_unnecessary": 0, "speed": 0},
                "duration": 600, "diff": {"total_files_changed": 0, "files_modified": [], "files_created": [], "files_deleted": [], "lines_added": 0, "lines_removed": 0},
                "hacks": [], "unnecessary": [], "failure_types": ["timeout"],
                "exit_code": -1,
            })
            print(f"    TIMEOUT")
        except Exception as e:
            results.append({
                "name": b["name"], "method": run_method,
                "difficulty": b.get("difficulty", "?"),
                "success": False, "score": 0,
                "breakdown": {"tests_pass": 0, "minimal_changes": 0, "no_hacks": 0, "no_unnecessary": 0, "speed": 0},
                "duration": 0, "diff": {"total_files_changed": 0, "files_modified": [], "files_created": [], "files_deleted": [], "lines_added": 0, "lines_removed": 0},
                "hacks": [], "unnecessary": [], "failure_types": ["error"],
                "exit_code": -1,
            })
            print(f"    ERROR: {e}")

    # ─── Summary ───
    passed = sum(1 for r in results if r["success"])
    total = len(results)
    total_time = sum(r["duration"] for r in results)
    avg_score = sum(r["score"] for r in results) / max(total, 1)

    print(f"\n{'='*70}")
    print(f" Results: {passed}/{total} passed | Avg score: {avg_score:.0f}/100 | Time: {total_time:.0f}s")
    print(f" Method: {run_method}")
    print(f"{'='*70}")

    for r in results:
        icon = "+" if r["success"] else "-"
        print(f"  [{icon}] {r['name']:30} score={r['score']:3}/100  {r['duration']:6.1f}s")

    # Failure patterns
    all_failures = {}
    for r in results:
        for ft in r.get("failure_types", []):
            all_failures[ft] = all_failures.get(ft, 0) + 1
    if all_failures:
        print(f"\n  Failure patterns:")
        for ft, count in sorted(all_failures.items(), key=lambda x: -x[1]):
            print(f"    {ft}: {count}x")

    # Save
    RESULTS_DIR.mkdir(exist_ok=True)
    result_file = RESULTS_DIR / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{run_method}.json"
    result_file.write_text(json.dumps({
        "timestamp": datetime.now().isoformat(),
        "method": run_method,
        "total": total,
        "passed": passed,
        "pass_rate": round(passed / total, 2),
        "avg_score": round(avg_score, 1),
        "total_duration": round(total_time, 1),
        "results": results,
    }, indent=2))
    print(f"\n  Saved: {result_file}\n")


if __name__ == "__main__":
    main()
