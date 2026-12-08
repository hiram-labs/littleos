"""Runtime context shared by commands and workflows."""
from __future__ import annotations

import json
from argparse import Namespace
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config
from .executor import Executor
from .logging import attach_file_handler
from .paths import resolve_workspace
from .state import BuildRecord, Operation, StateStore


@dataclass
class Context:
    args: Namespace
    root: Path
    config: Config
    workspace: Path
    state: StateStore
    executor: Executor
    logger: Any
    json_mode: bool = False
    verbose: bool = False
    operation: Operation | None = None
    build: BuildRecord | None = None
    _file_handler: Any = field(default=None, repr=False)

    def emit(self, payload: dict[str, Any], human: str | None = None) -> None:
        if self.json_mode:
            print(json.dumps(payload, indent=2, sort_keys=False))
        elif human is not None:
            print(human)

    def attach_operation(self, operation: Operation) -> None:
        self.operation = operation
        if self._file_handler is None:
            self._file_handler = attach_file_handler(self.logger, Path(operation.log_path))

    def close(self) -> None:
        if self._file_handler is not None:
            try:
                self.logger.removeHandler(self._file_handler)
                self._file_handler.close()
            finally:
                self._file_handler = None


def build_context(args: Namespace) -> Context:
    from .logging import setup_logging

    root = getattr(args, "_root", None)
    config: Config = args._config
    workspace = resolve_workspace(root or config.root, config.get("project.workspace"))
    logger = setup_logging(
        verbose=getattr(args, "verbose", False),
        json_logs=getattr(args, "log_json", False),
    )
    executor = Executor(logger)
    state = StateStore(workspace)
    return Context(
        args=args,
        root=root or config.root,
        config=config,
        workspace=workspace,
        state=state,
        executor=executor,
        logger=logger,
        json_mode=getattr(args, "json", False),
        verbose=getattr(args, "verbose", False),
    )
