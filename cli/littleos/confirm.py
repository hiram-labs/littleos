"""Confirmation policy for destructive operations."""
from __future__ import annotations

import sys
from typing import Any

from .errors import LittleOSError


def require_confirmation(
    ctx: Any,
    *,
    phrase: str,
    confirm: str | None = None,
    interactive_only: bool = False,
    destructive: bool = True,
    preamble: str | None = None,
) -> None:
    """Enforce typed confirmation or fail closed without mutating anything."""
    cfg = ctx.config
    if destructive and not cfg.get("deployment.require_confirmation", True):
        raise LittleOSError(
            "CONFIG_INVALID",
            "deployment.require_confirmation=false is not permitted for destructive operations",
            next_action="set deployment.require_confirmation to true",
        )

    tty = sys.stdin.isatty()
    if interactive_only:
        if not tty:
            raise LittleOSError(
                "CONFIRMATION_REQUIRED",
                "this operation is interactive only and requires a TTY",
                next_action="run the command from an interactive terminal",
            )
        if confirm is not None:
            raise LittleOSError(
                "CONFIRMATION_REQUIRED",
                "this operation does not accept --confirm; it requires interactive typed input",
            )

    if not tty:
        if confirm is None:
            raise LittleOSError(
                "CONFIRMATION_REQUIRED",
                "confirmation is required in a non-interactive context",
                next_action=f'rerun with --confirm "{phrase}"',
            )
        if confirm != phrase:
            raise LittleOSError(
                "CONFIRMATION_DECLINED",
                "the supplied --confirm phrase did not match",
                next_action=f'the exact phrase is: {phrase}',
            )
        return

    if preamble:
        print(preamble)
    print(f'Type exactly "{phrase}" to continue, or anything else to abort.')
    try:
        entered = input("> ").strip()
    except EOFError:
        entered = ""
    if entered != phrase:
        raise LittleOSError("CONFIRMATION_DECLINED", "confirmation was not provided")
