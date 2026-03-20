"""Custom tool system for agents.

Agents can define custom tools beyond the Claude CLI defaults.
Tools are defined in YAML and executed via shell commands or Python snippets.

Example YAML:
  tools:
    - name: run_tests
      type: shell
      command: "pytest tests/ -x"
      description: "Run the test suite"
    - name: http_get
      type: shell
      command: "curl -s {url}"
      description: "Fetch a URL"
    - name: lint
      type: shell
      command: "ruff check ."
      description: "Run linter"
"""

import asyncio
import json
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolDef:
    """A custom tool definition."""
    name: str
    type: str = "shell"  # "shell" or "python"
    command: str = ""
    description: str = ""
    timeout: int = 60

    def format_for_prompt(self) -> str:
        """Format this tool as a prompt description."""
        return f"- **{self.name}**: {self.description}"


@dataclass
class ToolResult:
    """Result from a tool execution."""
    name: str
    stdout: str
    stderr: str
    exit_code: int
    duration: float


def load_tools_from_list(tools_data: List[Dict[str, Any]]) -> List[ToolDef]:
    """Load tool definitions from a list of dicts (from YAML)."""
    tools = []
    for t in tools_data:
        if isinstance(t, str):
            # Simple string = shell command with name = the string
            tools.append(ToolDef(name=t, type="shell", command=t, description=t))
        elif isinstance(t, dict):
            tools.append(ToolDef(
                name=t.get("name", "unnamed"),
                type=t.get("type", "shell"),
                command=t.get("command", ""),
                description=t.get("description", t.get("command", "")),
                timeout=t.get("timeout", 60),
            ))
    return tools


def execute_tool(tool: ToolDef, args: Optional[Dict[str, str]] = None, work_dir: str = ".") -> ToolResult:
    """Execute a tool synchronously."""
    command = tool.command
    if args:
        try:
            command = command.format(**args)
        except KeyError:
            pass  # Leave unformatted placeholders

    start = time.time()
    try:
        if tool.type == "python":
            result = subprocess.run(
                ["python", "-c", command],
                capture_output=True, text=True, cwd=work_dir,
                timeout=tool.timeout,
            )
        else:
            result = subprocess.run(
                command, shell=True,
                capture_output=True, text=True, cwd=work_dir,
                timeout=tool.timeout,
            )
        return ToolResult(
            name=tool.name,
            stdout=result.stdout.strip(),
            stderr=result.stderr.strip(),
            exit_code=result.returncode,
            duration=time.time() - start,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(
            name=tool.name, stdout="", stderr=f"Timed out after {tool.timeout}s",
            exit_code=1, duration=time.time() - start,
        )
    except Exception as e:
        return ToolResult(
            name=tool.name, stdout="", stderr=str(e),
            exit_code=1, duration=time.time() - start,
        )


async def execute_tool_async(tool: ToolDef, args: Optional[Dict[str, str]] = None, work_dir: str = ".") -> ToolResult:
    """Execute a tool asynchronously."""
    command = tool.command
    if args:
        try:
            command = command.format(**args)
        except KeyError:
            pass

    start = time.time()
    try:
        if tool.type == "python":
            proc = await asyncio.create_subprocess_exec(
                "python", "-c", command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=work_dir,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=work_dir,
            )

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=tool.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return ToolResult(
                name=tool.name, stdout="", stderr=f"Timed out after {tool.timeout}s",
                exit_code=1, duration=time.time() - start,
            )

        return ToolResult(
            name=tool.name,
            stdout=stdout.decode().strip(),
            stderr=stderr.decode().strip(),
            exit_code=proc.returncode,
            duration=time.time() - start,
        )
    except Exception as e:
        return ToolResult(
            name=tool.name, stdout="", stderr=str(e),
            exit_code=1, duration=time.time() - start,
        )


def format_tools_for_prompt(tools: List[ToolDef]) -> str:
    """Format all custom tools as a prompt section."""
    if not tools:
        return ""
    lines = ["\n# Custom Tools Available"]
    lines.append("You can ask to run these tools by including in your output:")
    lines.append("```agent-lab-tool")
    lines.append('{"tool": "tool_name", "args": {"key": "value"}}')
    lines.append("```")
    lines.append("")
    for tool in tools:
        lines.append(tool.format_for_prompt())
    return "\n".join(lines)


def extract_tool_calls(output: str) -> List[Dict[str, Any]]:
    """Extract tool call requests from agent output."""
    import re
    pattern = r'```agent-lab-tool\s*\n(.*?)```'
    matches = re.findall(pattern, output, re.DOTALL)

    calls = []
    for match in matches:
        try:
            data = json.loads(match.strip())
            if isinstance(data, dict) and "tool" in data:
                calls.append(data)
        except json.JSONDecodeError:
            continue
    return calls
