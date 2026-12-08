"""Subprocess execution with argument arrays, timeouts and redaction."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .errors import LittleOSError
from .logging import redact_text, register_secret
from .util import tail_text


@dataclass
class CommandResult:
    args: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    cwd: str | None = None
    timed_out: bool = False
    metadata: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "args": self.args,
            "returncode": self.returncode,
            "duration_seconds": round(self.duration_seconds, 3),
            "cwd": self.cwd,
            "timed_out": self.timed_out,
            "log_path": self.metadata.get("log_path"),
            "stdout_tail": tail_text(self.stdout),
            "stderr_tail": tail_text(self.stderr),
        }


class Executor:
    """Runs external commands without a shell."""

    def __init__(self, logger: logging.Logger | None = None, *, dry_run: bool = False) -> None:
        self.logger = logger or logging.getLogger("littleos")
        self.dry_run = dry_run
        self._registered_env = False

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def run(
        self,
        args: Sequence[str],
        *,
        cwd: str | Path | None = None,
        timeout: float | None = None,
        check: bool = False,
        input_text: str | None = None,
        env: Mapping[str, str] | None = None,
        missing_code: str = "HOST_DEPENDENCY_MISSING",
        fail_code: str | None = None,
        capture: bool = True,
    ) -> CommandResult:
        argv = [str(a) for a in args]
        if not argv:
            raise LittleOSError("INTERNAL_ERROR", "empty command")
        executable = argv[0]
        if os.sep not in executable and self.which(executable) is None:
            raise LittleOSError(
                missing_code,
                f"required executable not found: {executable}",
                next_action=f"install or configure {executable}",
            )
        merged_env = dict(os.environ)
        if env:
            for key, value in env.items():
                if any(s in key.lower() for s in ("secret", "token", "password", "credential")):
                    register_secret(value)
                merged_env[key] = value
        display = " ".join(argv)
        self.logger.debug("run: %s (cwd=%s)", redact_text(display), cwd)
        if self.dry_run:
            return CommandResult(argv, 0, cwd=str(cwd) if cwd else None)
        started = time.monotonic()
        timed_out = False
        try:
            completed = subprocess.run(
                argv,
                cwd=str(cwd) if cwd else None,
                env=merged_env,
                input=input_text if input_text is not None else None,
                text=True,
                capture_output=capture,
                timeout=timeout,
                check=False,
            )
            returncode = completed.returncode
            stdout = completed.stdout or ""
            stderr = completed.stderr or ""
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            returncode = 124
            stdout = exc.stdout or "" if isinstance(exc.stdout, str) else ""
            stderr = exc.stderr or "" if isinstance(exc.stderr, str) else ""
        except FileNotFoundError:
            raise LittleOSError(
                missing_code,
                f"required executable not found: {executable}",
                next_action=f"install or configure {executable}",
            ) from None
        duration = time.monotonic() - started
        result = CommandResult(
            argv,
            returncode,
            redact_text(stdout),
            redact_text(stderr),
            duration,
            str(cwd) if cwd else None,
            timed_out,
        )
        self.logger.debug(
            "exit=%s duration=%.3fs cmd=%s", returncode, duration, redact_text(display)
        )
        if check and returncode != 0:
            code = fail_code or "INTERNAL_ERROR"
            reason = "timed out" if timed_out else f"exit code {returncode}"
            detail = (stderr or stdout).strip().splitlines()
            tail = detail[-1] if detail else ""
            raise LittleOSError(
                code,
                f"command failed ({reason}): {redact_text(executable)} {tail}".strip(),
                details=result.to_dict(),
            )
        return result
