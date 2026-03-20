"""Execution sandbox for verifying agent output."""

import asyncio
import subprocess
import time
from dataclasses import dataclass
from typing import Optional


@dataclass
class ExecutionResult:
    stdout: str
    stderr: str
    exit_code: int
    duration: float


def execute_code(
    command: str,
    work_dir: str = ".",
    timeout: int = 120,
) -> ExecutionResult:
    """Execute a verification command synchronously."""
    start = time.time()
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=timeout,
        )
        return ExecutionResult(
            stdout=result.stdout.strip(),
            stderr=result.stderr.strip(),
            exit_code=result.returncode,
            duration=time.time() - start,
        )
    except subprocess.TimeoutExpired:
        return ExecutionResult(
            stdout="",
            stderr=f"Command timed out after {timeout}s",
            exit_code=1,
            duration=time.time() - start,
        )
    except Exception as e:
        return ExecutionResult(
            stdout="",
            stderr=str(e),
            exit_code=1,
            duration=time.time() - start,
        )


async def execute_code_async(
    command: str,
    work_dir: str = ".",
    timeout: int = 120,
) -> ExecutionResult:
    """Execute a verification command asynchronously."""
    start = time.time()
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=work_dir,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return ExecutionResult(
                stdout="",
                stderr=f"Command timed out after {timeout}s",
                exit_code=1,
                duration=time.time() - start,
            )
        return ExecutionResult(
            stdout=stdout.decode().strip(),
            stderr=stderr.decode().strip(),
            exit_code=proc.returncode,
            duration=time.time() - start,
        )
    except Exception as e:
        return ExecutionResult(
            stdout="",
            stderr=str(e),
            exit_code=1,
            duration=time.time() - start,
        )
