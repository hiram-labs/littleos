"""Terraform adapter invoked with controlled working directories and arguments."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..executor import CommandResult, Executor
from ..logging import utc_now
from ..paths import infrastructure_dir
from ..util import version_at_least


class Terraform:
    def __init__(
        self,
        ctx: Any,
        working_dir: Path,
        *,
        executor: Executor | None = None,
    ) -> None:
        self.ctx = ctx
        self.working_dir = working_dir
        self.executor = executor or ctx.executor
        self.binary = ctx.config.get("host.tools.terraform.path") or "terraform"

    def _run(
        self,
        args: list[str],
        *,
        fail_code: str = "TERRAFORM_PLAN_FAILED",
        check: bool = False,
        timeout: float = 3600,
    ) -> CommandResult:
        self.working_dir.mkdir(parents=True, exist_ok=True)
        return self.executor.run(
            [self.binary, *args],
            cwd=self.working_dir,
            fail_code=fail_code,
            check=check,
            timeout=timeout,
        )

    def version(self) -> str | None:
        result = self._run(["version"], timeout=60)
        if result.returncode != 0:
            return None
        for line in result.stdout.splitlines():
            if line.startswith("Terraform v"):
                return line.split("v", 1)[1].strip()
        return None

    def require_supported_version(self) -> str:
        configured = str(self.ctx.config.get("host.tools.terraform.version") or "1.10.0")
        actual = self.version()
        if actual is None:
            raise LittleOSError(
                "HOST_DEPENDENCY_MISSING",
                "terraform is not available",
                next_action="install the pinned Terraform binary",
            )
        if not version_at_least(actual, "1.10"):
            raise LittleOSError(
                "HOST_DEPENDENCY_MISSING",
                f"Terraform {actual} is below the required 1.10 for native S3 state locking",
            )
        if configured and not version_at_least(actual, configured):
            raise LittleOSError(
                "HOST_DEPENDENCY_MISSING",
                f"Terraform {actual} is older than the pinned {configured}",
            )
        return actual

    def init(self, backend_config: dict[str, str] | None = None, *, migrate: bool = False) -> CommandResult:
        args = ["init", "-input=false", "-no-color"]
        if migrate:
            args.append("-migrate-state")
        for key, value in (backend_config or {}).items():
            if value:
                args.append(f"-backend-config={key}={value}")
        return self._run(args, check=True, timeout=600)

    def validate(self) -> CommandResult:
        return self._run(["validate", "-no-color"], check=True)

    def fmt_check(self) -> CommandResult:
        return self._run(["fmt", "-check", "-recursive", "-no-color"])

    def plan(self, *, var_file: Path | None = None, out: Path | None = None) -> CommandResult:
        args = ["plan", "-input=false", "-no-color"]
        if var_file is not None:
            args.append(f"-var-file={var_file}")
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            args.append(f"-out={out}")
        result = self._run(args, fail_code="TERRAFORM_PLAN_FAILED")
        self._save_log("plan", result)
        return result

    def show_json(self, plan_file: Path) -> dict[str, Any]:
        result = self._run(["show", "-json", str(plan_file)], timeout=600)
        if result.returncode != 0:
            return {}
        return json.loads(result.stdout or "{}")

    def apply(self, plan_file: Path | None = None) -> CommandResult:
        args = ["apply", "-input=false", "-no-color", "-auto-approve"]
        if plan_file is not None:
            args.append(str(plan_file))
        result = self._run(args, fail_code="TERRAFORM_PLAN_FAILED", timeout=7200)
        self._save_log("apply", result)
        return result

    def plan_destroy(
        self,
        *,
        var_file: Path | None = None,
        out: Path | None = None,
        targets: list[str] | None = None,
    ) -> CommandResult:
        args = ["plan", "-destroy", "-input=false", "-no-color"]
        if var_file is not None:
            args.append(f"-var-file={var_file}")
        for target in targets or []:
            args.append(f"-target={target}")
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            args.append(f"-out={out}")
        result = self._run(args, fail_code="TERRAFORM_PLAN_FAILED")
        self._save_log("destroy-plan", result)
        return result

    def destroy(
        self,
        *,
        var_file: Path | None = None,
        plan_file: Path | None = None,
        targets: list[str] | None = None,
    ) -> CommandResult:
        if plan_file is not None:
            args = ["apply", "-input=false", "-no-color", "-auto-approve", str(plan_file)]
        else:
            args = ["destroy", "-input=false", "-no-color", "-auto-approve"]
            if var_file is not None:
                args.append(f"-var-file={var_file}")
            for target in targets or []:
                args.append(f"-target={target}")
        result = self._run(args, fail_code="TERRAFORM_PLAN_FAILED", timeout=7200)
        self._save_log("destroy", result)
        return result

    def output(self) -> dict[str, Any]:
        result = self._run(["output", "-json"], timeout=300)
        if result.returncode != 0:
            return {}
        raw = json.loads(result.stdout or "{}")
        return {key: value.get("value") for key, value in raw.items()}

    def _save_log(self, phase: str, result: CommandResult) -> None:
        directory = self.ctx.workspace / "terraform" / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{phase}-{utc_now().replace(':', '')}.log"
        path.write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
        result.metadata["log_path"] = str(path)

    def environment_dir(self, environment: str) -> Path:
        return infrastructure_dir(self.ctx.root) / "environments" / environment

    def stage_environment(self, environment: str) -> Path:
        source_root = infrastructure_dir(self.ctx.root)
        if not (source_root / "environments" / environment).exists():
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                f"Terraform environment not found: {source_root / 'environments' / environment}",
            )
        target_root = self.ctx.workspace / "terraform" / "aws"
        if target_root.exists():
            shutil.rmtree(target_root)
        shutil.copytree(source_root, target_root)
        return target_root / "environments" / environment
