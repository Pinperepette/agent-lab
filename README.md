# Agent Lab

CLI tool to orchestrate teams of Claude Code agents. Define agents with different roles in a YAML file, Agent Lab runs them in parallel respecting dependencies, manages git branches, merges, and collects results.

## Installation

```bash
# Base (CLI only)
pip install -e .

# With Web UI
pip install -e ".[web]"

# With internet access for agents (search, fetch, scrape, API calls)
pip install -e ".[internet]"

# Everything
pip install -e ".[web,internet,dev]"
```

Requires [Claude Code](https://docs.anthropic.com/en/docs/claude-code) installed and configured (`claude` available in PATH).

For internet-enabled research, optionally run [SearXNG](https://github.com/searxng/searxng) in Docker for web search:

```bash
docker run -d --name searxng -p 8888:8080 searxng/searxng
```

## Quick Start

```bash
# Create a sample team
agent-lab init

# Run
agent-lab run team.yaml --verbose

# Or launch a single agent on the fly
agent-lab solo "security expert" "Review ./src for vulnerabilities"

# Web UI
agent-lab web
# Open http://127.0.0.1:8420
```

---

## Key Concepts

### Agents

Each agent has a **name**, a **role**, and a **mode**:

| Mode     | Behavior                             | Default tools                           |
|----------|--------------------------------------|-----------------------------------------|
| `code`   | Reads and modifies files, does work  | Read, Write, Edit, Glob, Grep, Bash     |
| `report` | Analysis only, does not modify files | Read, Glob, Grep, Bash                  |

### Teams

A team groups agents with a common **task**. Three strategies:

- **`pipeline`** (default) — Agents run in **waves**. Dependencies (`depends_on`) determine order. Agents in the same wave run in parallel.
- **`orchestrated`** — An **orchestrator** agent dynamically decides which workers to call and in what order.
- **`adaptive`** — A goal-driven loop with controller, evaluator, and shared state.

### Waves and Dependencies

```
Wave 1: [planner]           # no dependencies, starts immediately
Wave 2: [dev-A, dev-B]      # both depend on planner, run in parallel
Wave 3: [integrator]        # depends on dev-A and dev-B
```

If a wave has multiple `code` agents in a git repo, Agent Lab creates a **branch per agent** and auto-merges after the wave.

---

## YAML Format

### Basic Example

```yaml
name: "my-team"
task: "Implement a validation module with tests"
work_dir: "."

agents:
  - name: planner
    role: "Analyze the task and create a detailed plan"
    mode: report
    model: sonnet

  - name: developer
    role: "Implement the plan by writing code"
    mode: code
    model: sonnet
    depends_on: [planner]

  - name: reviewer
    role: "Review the code and fix issues"
    mode: code
    model: sonnet
    depends_on: [developer]
```

### Full Field Reference

#### Team Fields

| Field                | Type   | Default      | Description                                              |
|----------------------|--------|--------------|----------------------------------------------------------|
| `name`               | string | (required)   | Team name                                                |
| `task`               | string | (required)   | Global task for the team                                 |
| `work_dir`           | string | `"."`        | Working directory                                        |
| `strategy`           | string | `"pipeline"` | `"pipeline"`, `"orchestrated"`, or `"adaptive"`          |
| `orchestrator`       | string | —            | Orchestrator agent name (orchestrated strategy only)     |
| `allow_dynamic_deps` | bool   | `false`      | Enable dynamic agent activation                          |
| `smart_merge`        | bool   | `false`      | Use AI to resolve git conflicts automatically            |
| `shared_state`       | dict   | —            | JSON schema for shared state between agents              |
| `budget_tokens`      | int    | `0`          | Max estimated token budget (0 = unlimited)               |
| `goals`              | list   | —            | Success conditions for adaptive runtime                  |
| `stop`               | dict   | —            | Safety limits (max_iterations, max_duration)             |
| `system_agents`      | dict   | —            | System role map: controller, evaluator, planner          |

#### Agent Fields

| Field                    | Type       | Default    | Description                                          |
|--------------------------|------------|------------|------------------------------------------------------|
| `name`                   | string     | (required) | Unique agent identifier                              |
| `role`                   | string     | (required) | Role description                                     |
| `task`                   | string     | —          | Agent-specific task (overrides team task)             |
| `mode`                   | string     | `"code"`   | `"code"` or `"report"`                               |
| `model`                  | string     | `"sonnet"` | Claude model: `haiku`, `sonnet`, `opus`              |
| `effort`                 | string     | `"high"`   | Effort level: `low`, `medium`, `high`, `max`         |
| `timeout`                | int        | `600`      | Timeout in seconds                                   |
| `depends_on`             | list[str]  | `[]`       | Names of agents this depends on                      |
| `allowed_tools`          | list[str]  | —          | Tool allowlist override                              |
| `disallowed_tools`       | list[str]  | —          | Explicitly disallowed tools                          |
| `cache_ttl`              | int        | `0`        | Cache seconds (0 = disabled)                         |
| `context_mode`           | string     | `"full"`   | Context compression: `full`, `summary`, `relevant`   |
| `max_context_lines`      | int        | `500`      | Max context lines from dependencies                  |
| `review_by`              | string     | —          | Reviewer agent name                                  |
| `max_review_loops`       | int        | `0`        | Max review cycles (0 = no review)                    |
| `review_criteria`        | string     | —          | Custom reviewer prompt                               |
| `verify_command`         | string     | —          | Verification command (e.g., `pytest`, `npm test`)    |
| `max_verify_retries`     | int        | `2`        | Retries if verification fails                        |
| `dynamic`                | bool       | `false`    | Only activated via directives                        |
| `priority`               | string     | `"normal"` | Priority: `critical`, `high`, `normal`, `low`        |
| `custom_tools`           | list       | —          | Custom tools (shell/python) for the agent            |
| `validators`             | list       | —          | Output validators for smart retry                    |
| `max_validation_retries` | int        | `2`        | Retries if validation fails                          |

---

## CLI Commands

### `agent-lab run <file.yaml>`

Run a full team.

```bash
agent-lab run team.yaml
agent-lab run team.yaml --verbose              # full output per agent
agent-lab run team.yaml --work-dir ./my-project
agent-lab run team.yaml --permission-mode auto # default|plan|auto|bypassPermissions
agent-lab run team.yaml --no-cache             # skip cache
```

### `agent-lab solo <role> <task>`

Run a single agent on the fly without YAML.

```bash
agent-lab solo "security expert" "Check ./src for vulnerabilities"
agent-lab solo "code reviewer" "Review the last commit" --model opus
agent-lab solo "documenter" "Write documentation for ./lib" --no-cache
```

### `agent-lab validate <file.yaml>`

Validate YAML without running anything. Shows agents, dependencies, and waves.

```bash
agent-lab validate team.yaml
```

### `agent-lab init`

Create a sample `team.yaml` in the current directory.

### `agent-lab web`

Launch the Web UI with visual editor, real-time runner, and history.

```bash
agent-lab web                        # http://127.0.0.1:8420
agent-lab web --port 9000
agent-lab web --teams-dir ./my-teams
agent-lab web --host 0.0.0.0        # expose on network
```

### `agent-lab auto <task>`

Zero-config execution with adaptive runtime. Automatically selects team, goals, and stop conditions.

```bash
agent-lab auto "fix the failing tests"                    # default: mode fix
agent-lab auto "add email validation" --mode build        # design + implement + test
agent-lab auto "review ./src for security" --mode review  # multi-aspect review
agent-lab auto "add tests for auth module" --mode test    # write and fix tests
agent-lab auto "research Python API security" --mode research  # web research with internet
agent-lab auto "fix bug" --model haiku                    # use haiku to save tokens
```

Modes: `fix` (default), `build`, `review`, `test`, `research`.

The `research` mode gives agents internet access — they can search the web, fetch pages, call APIs, and download files. Requires `pip install -e ".[internet]"` and optionally SearXNG for search.

### `agent-lab metrics`

Display quality metrics from adaptive runs.

```bash
agent-lab metrics                    # show latest run
agent-lab metrics --compare          # compare all runs
agent-lab metrics --work-dir ./proj  # metrics for a specific project
```

### `agent-lab replay <trace_file>`

Interactive replay of a trace for debugging.

```bash
agent-lab replay .agent-lab-traces/20260319_143000.jsonl         # summary
agent-lab replay .agent-lab-traces/20260319_143000.jsonl --step  # step-by-step
```

---

## Features

### Memory Layer (Context Compression)

When an agent receives output from a dependency, the context can be compressed to avoid passing thousands of unnecessary lines.

```yaml
agents:
  - name: developer
    depends_on: [planner]
    context_mode: summary       # "full" | "summary" | "relevant"
    max_context_lines: 200
```

| Mode       | Behavior                                                        |
|------------|-----------------------------------------------------------------|
| `full`     | Truncate to `max_context_lines` (default)                       |
| `summary`  | Extract markdown headers, code blocks, and conclusions          |
| `relevant` | Filter paragraphs by keywords extracted from the agent's role   |

For very long output (>500 lines in summary mode), Agent Lab can call `haiku` for an automatic summary.

### Review Loop

An agent can be reviewed by another agent. If the reviewer responds REJECT, the agent is re-run with feedback.

```yaml
agents:
  - name: developer
    role: "Implement the feature"
    mode: code
    review_by: reviewer          # who reviews
    max_review_loops: 2          # max 2 attempts

  - name: reviewer
    role: "Review the code"
    mode: report
    review_criteria: >
      Check for bugs, security, and quality.
      Write APPROVE if the code is good, or REJECT with specific feedback.
```

Flow:
1. `developer` runs the task
2. `reviewer` analyzes output and writes APPROVE or REJECT
3. If REJECT, `developer` re-runs with reviewer feedback
4. Repeats until APPROVE or `max_review_loops` reached

Recognized keywords: `APPROVE`, `PASS`, `LGTM` (accept) / `REJECT`, `FAIL` (reject).

### Execution Sandbox (Code Verification)

After agent execution, Agent Lab can run a verification command. If it fails, the agent is re-run with the error as context.

```yaml
agents:
  - name: developer
    mode: code
    verify_command: "pytest tests/ -x"   # any shell command
    max_verify_retries: 2                # re-run up to 2 times
```

Execution order:
1. Agent runs the task
2. Review loop (if configured) — innermost
3. Verify command — outermost
4. If verify fails, the agent receives stdout/stderr and restarts

### Dynamic Dependencies (Conditional Activation)

Agents marked `dynamic: true` are not run automatically. They're activated only when another agent emits a **directive** in its output.

```yaml
allow_dynamic_deps: true

agents:
  - name: analyzer
    role: "Analyze the code and decide if a fix is needed"
    mode: report

  - name: fixer
    role: "Fix the issues found"
    mode: code
    dynamic: true
    depends_on: [analyzer]
```

To activate a dynamic agent, the agent must include in its output:

```html
<!-- agent-lab:next {"activate": ["fixer"], "context": {"priority": "high"}} -->
```

### Smart Merge (AI Conflict Resolution)

When multiple `code` agents work in parallel on separate branches, merges can produce conflicts. With `smart_merge: true`, Agent Lab uses Claude (sonnet) to resolve conflicts automatically.

```yaml
smart_merge: true
```

If the standard merge fails:
1. Agent Lab finds conflicted files
2. For each file, extracts `<<<<<<<` / `=======` / `>>>>>>>` blocks
3. Calls Claude sonnet with full file context
4. If resolution succeeds, auto-commits
5. If it fails, aborts the merge (as before)

### Response Cache

Avoid re-running identical agents. Useful during development when re-running the same team repeatedly.

```yaml
agents:
  - name: planner
    cache_ttl: 3600    # cache valid for 1 hour (in seconds)
```

Cache is based on SHA256 of: system prompt + prompt + model + effort. Files are saved in `.agent-lab-cache/`.

```bash
agent-lab run team.yaml --no-cache   # disable for a single run
```

### Shared State (Structured Global State)

Every agent reads and writes to a shared JSON state. The state is passed in the prompt and each agent can emit patches to update it.

```yaml
shared_state:
  plan: {}
  files_modified: []
  tests_passed: null
  issues: []
  decisions: []
```

To update the state, an agent includes in its output:
````
```agent-lab-state
{"tests_passed": true, "files_modified": ["src/main.py"]}
```
````

Patches are applied with recursive merge: dicts are merged, scalars and lists are replaced. State flows wave to wave — each agent sees all changes from previous agents.

### Custom Tools

Agents can use custom tools beyond Claude Code's built-in ones. Tools are defined in YAML and executed via shell.

```yaml
agents:
  - name: developer
    custom_tools:
      - name: run_tests
        type: shell
        command: "pytest tests/ -x"
        description: "Run the test suite"
      - name: lint
        type: shell
        command: "ruff check ."
        description: "Run linter"
```

### Smart Retry (Semantic Validation)

Agent Lab can validate agent output and retry with feedback if validation fails.

```yaml
agents:
  - name: developer
    validators:
      - not_empty
      - {type: min_lines, value: 10}
      - {type: contains, value: "def "}
      - no_errors
      - has_code
    max_validation_retries: 2
```

Available validators: `not_empty`, `min_lines`, `contains`, `not_contains`, `json`, `no_errors`, `regex`, `has_code`.

### Smart Scheduler (Priority and Budget)

Control execution order and costs with per-agent priority and global budget.

```yaml
budget_tokens: 100000

agents:
  - name: planner
    priority: critical    # runs first in the wave
    model: opus

  - name: developer
    priority: high
    model: sonnet

  - name: logger
    priority: low
    model: haiku
```

Priorities: `critical` > `high` > `normal` > `low`

When budget runs low, Agent Lab suggests model downgrades (opus -> sonnet -> haiku) and skips agents if budget is exhausted.

### Internet Tools (Web Search, Fetch, Scrape, API)

Agents can access the internet for research tasks. Install with `pip install -e ".[internet]"`.

Available tools (agents call via Bash):

```bash
# Search the web (uses SearXNG local or DuckDuckGo fallback)
python -c "from agent_lab.web_tools import search; print(search('your query'))"

# Fetch and read a web page (extracts text, removes scripts/nav)
python -c "from agent_lab.web_tools import fetch; print(fetch('https://docs.python.org/'))"

# Scrape with CSS selectors
python -c "from agent_lab.web_tools import scrape; print(scrape('https://example.com', 'h1,p'))"

# REST API calls
python -c "from agent_lab.web_tools import api_call; print(api_call('GET', 'https://api.github.com/repos/user/repo'))"

# Download files
python -c "from agent_lab.web_tools import download; print(download('https://example.com/data.csv', 'data.csv'))"
```

For best search results, run SearXNG in Docker:

```bash
docker run -d --name searxng -p 8888:8080 searxng/searxng
```

The `research` mode in `agent-lab auto` automatically gives agents internet access.

### Execution Replay (Full Trace)

Every execution is saved as a JSONL trace in `.agent-lab-traces/`. The trace contains all data for debugging: prompts, outputs, state patches, tool calls, review verdicts, verify results, budget tracking, and timing.

```bash
agent-lab replay .agent-lab-traces/20260319_143000_000000.jsonl
agent-lab replay .agent-lab-traces/20260319_143000_000000.jsonl --step
```

### Observability

Every execution automatically tracks:

| Metric         | Description                          |
|----------------|--------------------------------------|
| `start_time`   | Start timestamp                      |
| `end_time`     | End timestamp                        |
| `retry_count`  | Rate limit retries                   |
| `token_count`  | Estimated tokens (output length / 4) |
| `duration`     | Total duration in seconds            |

---

## Adaptive Runtime (v1.0)

The fundamental architectural shift: from "run static waves" to "decisional loop until goals are met".

### Strategy `adaptive`

```yaml
strategy: adaptive
```

The runtime doesn't run fixed waves. Instead:

```
loop:
  1. Planner updates the plan
  2. Controller reads state -> decides who to run
  3. Runs selected agents
  4. Code awareness: analyzes changes (git diff)
  5. Updates state with results and patches
  6. Evaluator assesses quality
  7. Checks goals
  8. If goals met -> stop
  9. If stop condition -> stop
  10. Otherwise -> back to 1
```

### Goals (Success Conditions)

```yaml
goals:
  - type: state_equals
    key: tests_passed
    value: true
  - type: state_empty
    key: issues
  - type: command_succeeds
    command: "pytest tests/ -x"
```

Available types: `state_equals`, `state_not_empty`, `state_empty`, `command_succeeds`, `all_agents_passed`.

Goals support dot notation: `plan.status`, `nested.deep.key`.

### Stop Conditions (Safety Limits)

```yaml
stop:
  max_iterations: 10
  max_duration: 600
  max_consecutive_failures: 3
```

### System Agents

```yaml
system_agents:
  controller: controller-agent-name
  evaluator: evaluator-agent-name
  planner: planner-agent-name
```

| Role           | Purpose                                                    |
|----------------|------------------------------------------------------------|
| **Controller** | Reads state, decides which agents to run next              |
| **Evaluator**  | Assesses overall quality, can decide to stop the loop      |
| **Planner**    | Maintains and updates the plan during execution            |

### System Reliability

The runtime verifies invariants at every step. If an invariant is violated, the system logs it, attempts recovery, and stops if recovery fails.

- **State always valid**: every state is JSON-serializable, every patch validated before application
- **Controller always produces a decision**: if structured block is missing, system attempts text recovery
- **Evaluator always produces a verdict**: same, automatic recovery
- **Worker produces useful output**: non-empty check and minimum length

### Smart Loop

The adaptive runtime prevents useless loops:

- **Repetition penalty**: agents run many times accumulate penalties. After 3+ executions with failures, they're skipped
- **Convergence**: if state doesn't change for 3 consecutive iterations, the loop stops
- **Consecutive failures**: after N failures in a row (default 3), automatic stop
- **Budget**: when tokens run out, stop with model downgrades

---

## Strategy Comparison

| Aspect          | `pipeline`                      | `orchestrated`                  | `adaptive`                       |
|-----------------|---------------------------------|---------------------------------|----------------------------------|
| Flow            | Static waves (DAG)              | Single orchestrator             | Decisional loop                  |
| Decisions       | YAML (static)                   | 1 agent decides everything      | Controller + state + goals       |
| When it stops   | All waves completed             | Orchestrator decides            | Goals met or stop condition      |
| State           | Optional                        | Not supported                   | Central to everything            |
| When to use     | Structured, predictable tasks   | Exploratory tasks with 1 decider| Complex, goal-driven tasks       |

---

## Web UI

```bash
agent-lab web --teams-dir ./my-teams
```

To load the included examples directly in the Web UI:

```bash
agent-lab web --teams-dir ./examples
```

### Builder Tab

![Builder Tab](docs/screenshot.png)

Interactive visual editor:
- **Drag & drop** agents between waves
- **Connect** agents by dragging port to port
- **Detail panel** with all fields (context mode, review, verify, dynamic, priority...)
- **Team checkboxes**: "Dynamic deps" and "Smart merge"
- **Strategy selector**: Pipeline, Orchestrated, Adaptive
- **Pre-built templates** (Code Review, Build Feature, Brainstorm, Smart Team, Adaptive Fix, Adaptive Build)
- **Validate** and **Dry Run** to verify without executing

### Runner Tab

Real-time execution via WebSocket:
- Streaming output per agent with navigation tabs
- Wave progress bar
- Status badges: pending, running, done, failed
- **State panel**: live shared state, goal progress, metrics (for adaptive)
- Toast notifications for events: merge, review, verify, goals, convergence
- Cancel button to stop
- JSON export and output copy

### Files Tab

- Saved YAML team list
- Execution history with details and per-agent output

---

## Included Examples

| File                            | Description                                          |
|---------------------------------|------------------------------------------------------|
| `examples/simple.yaml`          | Single haiku agent greeting. Smoke test.             |
| `examples/code-review.yaml`     | 3 parallel reviewers + 1 fixer                       |
| `examples/build-feature.yaml`   | Sequential pipeline: architect -> dev -> test -> review |
| `examples/parallel-coders.yaml` | 2 parallel code agents with auto-merge + integrator  |
| `examples/brainstorm.yaml`      | 3 report agents in chain. No file modifications.     |
| `examples/orchestrated.yaml`    | Orchestrated strategy: coordinator decides everything|
| `examples/v02-features.yaml`    | Demos: cache, context compression, review, sandbox   |
| `examples/v03-full.yaml`        | Demos: shared state, custom tools, validators, budget|
| `examples/adaptive.yaml`        | Full adaptive runtime with goals and stop conditions |

---

## How It Works Under the Hood

1. **YAML -> TeamDef** — File is parsed into Python dataclasses
2. **execution_order()** — Computes waves with topological sort on dependencies
3. **For each wave:**
   - If multiple code agents in a git repo -> create branch per agent
   - Run agents in parallel (ThreadPoolExecutor / asyncio)
   - Each agent receives dependency outputs as context
   - Review loop (if configured): run reviewer, retry on REJECT
   - Verify command (if configured): run command, retry on failure
   - Parse directives for dynamic activation
4. **Merge branches** (if needed) -> smart merge if enabled
5. **Results** — Output, exit code, duration, metrics per agent

### Rate Limiting

If Claude returns a rate limit error (429, 529, overloaded...), Agent Lab auto-retries with exponential backoff: 30s, 60s, 90s, 120s, 150s (max 5 retries).

### Branches and Merge

```
main ─────────┬──── agent-lab/team/dev-A ────┐
              │                               ├── merge back to main
              └──── agent-lab/team/dev-B ────┘
```

Each branch auto-commits (`git add -A && git commit`) after agent execution.

---

## Project Management

Agent Lab includes a management layer for multi-task projects with closed-loop execution.

### `agent-lab project start <goal>`

Decompose a high-level goal into tasks and execute them sequentially with feedback.

```bash
# Basic (strict decomposition)
agent-lab project start "Fix failing tests and add validation" --name my-fix

# Hybrid mode: explorer proposes ideas, validates, then executes with feedback loop
agent-lab project start "Improve this API" --mode hybrid --name api-improve

# With budget limit
agent-lab project start "Refactor auth" --budget 50000 --mode hybrid

# Skip confirmation
agent-lab project start "Add tests" --yes
```

Modes:
- **`strict`** (default) — decomposes goal into tasks, executes them
- **`hybrid`** — explorer proposes creative ideas, validates them into tasks, generates follow-up tasks based on execution results (closed-loop)
- **`explore`** — only proposes ideas, no execution

### `agent-lab project resume <name>`

Resume a paused or interrupted project.

```bash
agent-lab project resume my-fix
```

### `agent-lab project status [name]`

Show project progress, task breakdown, and execution history.

```bash
agent-lab project status              # list all projects
agent-lab project status my-fix       # detailed view
```

### `agent-lab explore <goal>`

Explore ideas for a goal without creating a project or executing anything.

```bash
agent-lab explore "Improve API performance and reliability"
```

### Management Features

- **Task decomposition** with behavioral acceptance criteria
- **Priority-based scheduling** (tasks that unblock others run first)
- **Hard signal validation** (tests, file checks, exit codes)
- **Contradiction detection** (code changed but tests unchanged, etc.)
- **Confidence scoring** per task (0-100%)
- **Smart retry** with failure diagnosis (not blind repeat)
- **Auto-debug** after repeated failures (creates analysis task)
- **Git branch-per-task** isolation (merge on success, discard on failure)
- **Cost tracking** per task and cumulative (tokens + duration)
- **Strategic skip/downgrade** when budget is tight
- **Closed-loop feedback** (hybrid mode: follow-up tasks generated from results)
- **Domain adapters** (code, web, data, content) for validation

### Web UI Projects Tab

The Web UI includes a Projects tab for visual project management:

- **Task Flow Timeline** — vertical timeline with status, confidence, follow-up connections
- **Task Detail Panel** — click any task to see WHY it was created, decision, signals, confidence breakdown, file changes
- **Execution Timeline** — real-time timestamped event log
- **Dry Run** — preview generated tasks without executing

```bash
agent-lab web --teams-dir /path/to/project
# Open http://127.0.0.1:8420 → Projects tab
```

---

## Project Structure

```
agent_lab/
  __init__.py          # version
  models.py            # AgentDef, TeamDef, load_team
  runner.py            # synchronous execution, build_prompt, build_claude_command
  cli.py               # Click commands
  display.py           # Rich terminal output
  cache.py             # response cache with SHA256 + TTL
  memory.py            # context compression (full/summary/relevant)
  sandbox.py           # verification command execution
  directives.py        # directive parsing for dynamic agents
  smart_merge.py       # AI-powered git conflict resolution
  state.py             # shared JSON state between agents
  tools.py             # custom tool system (shell/python)
  validation.py        # semantic output validation + smart retry
  scheduler.py         # priority, model costs, budget tracking
  trace.py             # full execution trace + replay
  goals.py             # goal conditions + stop conditions
  awareness.py         # code change analysis (git diff, risk)
  protocol.py          # structured prompt/output format
  runtime.py           # adaptive runtime loop (strategy=adaptive)
  invariants.py        # system invariants + automatic recovery
  metrics.py           # quality metrics: convergence, costs, success rate
  project.py           # Project/Task data models, persistence
  manager.py           # management loop: decompose -> execute -> review
  explorer.py          # creative idea generation + follow-up tasks
  adapters.py          # domain-specific validation (code/web/data/content)
  web_tools.py         # internet access: search, fetch, scrape, API, download
  web_tools_presets.py # pre-built tool definitions for agents
  web/
    app.py             # FastAPI + WebSocket (teams + projects)
    api_models.py      # Pydantic schemas
    async_runner.py    # async execution with streaming
    static/            # frontend (HTML/CSS/JS)
tests/
  test_models.py       # model and YAML loading tests
  test_state.py        # shared state tests
  test_validation.py   # output validation tests
  test_memory.py       # context compression tests
  test_scheduler.py    # priority and budget tests
  test_cache.py        # response cache tests
  test_goals.py        # goal evaluation tests
  test_runner.py       # runner helper tests
  test_project.py      # project persistence tests
  test_manager.py      # management layer tests
  test_explorer.py     # explorer + follow-up tests
  test_adapters.py     # domain adapter tests
  test_web_tools.py    # internet tools tests
```

---

## Troubleshooting

**`claude: command not found`**
Install Claude Code: `npm install -g @anthropic-ai/claude-code`

**Continuous rate limiting**
Reduce parallelism by adding more dependencies, or use `model: haiku` for less critical agents.

**Merge conflict with smart_merge off**
The merge is aborted and the agent shows as completed but its changes are not integrated. Enable `smart_merge: true` for automatic resolution.

**Stale cache**
Delete `.agent-lab-cache/` or use `--no-cache`.

**Web UI won't start**
Make sure you have web dependencies: `pip install -e ".[web]"`

---

## Star History

<a href="https://www.star-history.com/?repos=Pinperepette%2Fagent-lab&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/image?repos=Pinperepette/agent-lab&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/image?repos=Pinperepette/agent-lab&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/image?repos=Pinperepette/agent-lab&type=date&legend=top-left" />
 </picture>
</a>

## License

MIT
