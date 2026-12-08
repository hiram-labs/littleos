"""LittleOS command-line entrypoint."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
from collections.abc import Callable
from typing import Any

from . import __version__
from .commands import (
    artifacts_cmd,
    build_cmd,
    cloud_cmd,
    device_cmd,
    global_cmd,
    host_cmd,
    source_cmd,
    ui_cmd,
)
from .config import load_config
from .context import build_context
from .errors import LittleOSError
from .logging import utc_now
from .paths import repo_root

_TERMINATED = False


def _term_handler(signum: int, frame: object) -> None:
    global _TERMINATED
    _TERMINATED = True
    raise KeyboardInterrupt


def _global_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS, help="project configuration path")
    parent.add_argument("--profile", default=argparse.SUPPRESS, help="build profile name")
    parent.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")
    parent.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS, help="verbose logging")
    parent.add_argument("--log-json", action="store_true", default=argparse.SUPPRESS, help="structured JSON logs")
    return parent


def build_parser() -> argparse.ArgumentParser:
    global_parent = _global_parent()
    parser = argparse.ArgumentParser(
        prog="littleos",
        description="LittleOS AOSP build, cloud and device platform",
        parents=[global_parent],
    )
    parser.add_argument("--version", action="version", version=f"littleos {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def leaf(parent: Any, name: str, *, func: Callable[..., int], record: bool, help_text: str) -> Any:
        p = parent.add_parser(name, parents=[global_parent], help=help_text)
        p.set_defaults(func=func, record_operation=record, command_path=name)
        return p

    install = leaf(sub, "install", func=global_cmd.cmd_install, record=False, help_text="install the CLI into an isolated environment")
    install.add_argument("--uninstall", action="store_true")

    init = leaf(sub, "init", func=global_cmd.cmd_init, record=False, help_text="create project configuration and workspace")
    init.add_argument("--force", action="store_true")

    config = sub.add_parser("config", help="configuration inspection")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    leaf(config_sub, "validate", func=global_cmd.cmd_config_validate, record=False, help_text="validate configuration")
    show = leaf(config_sub, "show", func=global_cmd.cmd_config_show, record=False, help_text="show effective configuration")
    show.add_argument("--effective", action="store_true")
    explain = leaf(config_sub, "explain", func=global_cmd.cmd_config_explain, record=False, help_text="explain a configuration value")
    explain.add_argument("key")

    leaf(sub, "doctor", func=global_cmd.cmd_doctor, record=False, help_text="run host, config, source, cloud and device checks")

    plan = leaf(sub, "plan", func=global_cmd.cmd_plan, record=False, help_text="show planned actions without mutating")
    plan.add_argument("target", nargs="+")

    leaf(sub, "status", func=global_cmd.cmd_status, record=False, help_text="summarise workspace state")

    operations = sub.add_parser("operations", help="operation records")
    operations_sub = operations.add_subparsers(dest="operations_command", required=True)
    leaf(operations_sub, "list", func=global_cmd.cmd_operations_list, record=False, help_text="list recent operations")
    show_op = leaf(operations_sub, "show", func=global_cmd.cmd_operations_show, record=False, help_text="show an operation")
    show_op.add_argument("operation_id")
    resume = leaf(operations_sub, "resume", func=global_cmd.cmd_operations_resume, record=False, help_text="resume a resumable operation")
    resume.add_argument("operation_id")
    cancel = leaf(operations_sub, "cancel", func=global_cmd.cmd_operations_cancel, record=False, help_text="cancel an operation")
    cancel.add_argument("operation_id")

    locks = sub.add_parser("locks", help="advisory lock inspection")
    locks_sub = locks.add_subparsers(dest="locks_command", required=True)
    leaf(locks_sub, "list", func=global_cmd.cmd_locks_list, record=False, help_text="list locks")
    clear = leaf(locks_sub, "clear", func=global_cmd.cmd_locks_clear, record=False, help_text="clear a stale lock")
    clear.add_argument("name")

    host = sub.add_parser("host", help="host preparation and verification")
    host_sub = host.add_subparsers(dest="host_command", required=True)
    leaf(host_sub, "inspect", func=host_cmd.cmd_host_inspect, record=False, help_text="inspect the host")
    prepare = leaf(host_sub, "prepare", func=host_cmd.cmd_host_prepare, record=True, help_text="prepare the host")
    prepare.add_argument("--plan", action="store_true")
    leaf(host_sub, "verify", func=host_cmd.cmd_host_verify, record=False, help_text="verify the host")
    cleanup = leaf(host_sub, "cleanup", func=host_cmd.cmd_host_cleanup, record=True, help_text="remove selected caches")
    cleanup.add_argument("--cache", action="store_true")
    cleanup.add_argument("--ccache", action="store_true")
    cleanup.add_argument("--out", action="store_true")
    cleanup.add_argument("--logs", action="store_true")

    source = sub.add_parser("source", help="AOSP source management")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    sync = leaf(source_sub, "sync", func=source_cmd.cmd_source_sync, record=True, help_text="sync AOSP source")
    sync.add_argument("--discard-local-changes", action="store_true")
    sync.add_argument("--plan", action="store_true")
    leaf(source_sub, "status", func=source_cmd.cmd_source_status, record=False, help_text="source status")
    leaf(source_sub, "verify", func=source_cmd.cmd_source_verify, record=False, help_text="verify source against the lock")
    lock = leaf(source_sub, "lock", func=source_cmd.cmd_source_lock, record=True, help_text="write the source lock")
    lock.add_argument("--allow-dirty", action="store_true")

    vendor = sub.add_parser("vendor", help="vendor resource management")
    vendor_sub = vendor.add_subparsers(dest="vendor_command", required=True)
    leaf(vendor_sub, "acquire", func=source_cmd.cmd_vendor_acquire, record=True, help_text="acquire vendor resources")
    leaf(vendor_sub, "verify", func=source_cmd.cmd_vendor_verify, record=False, help_text="verify vendor resources")

    build = sub.add_parser("build", parents=[global_parent], help="build the OS")
    build.set_defaults(
        func=build_cmd.cmd_build_run,
        record_operation=True,
        command_path="build",
        plan=False,
        remote=False,
        detach=False,
        jobs=None,
    )
    build.add_argument("--local", action="store_true")
    build.add_argument("--remote", action="store_true")
    build.add_argument("--jobs", type=int)
    build.add_argument("--plan", action="store_true")
    build.add_argument("--detach", action="store_true")
    build_sub = build.add_subparsers(dest="build_command")
    leaf(build_sub, "status", func=build_cmd.cmd_build_status, record=False, help_text="build status").add_argument("build_id", nargs="?")
    logs = leaf(build_sub, "logs", func=build_cmd.cmd_build_logs, record=False, help_text="build logs")
    logs.add_argument("build_id")
    logs.add_argument("--follow", action="store_true")
    logs.add_argument("--since-offset", type=int, default=0)
    leaf(build_sub, "attach", func=build_cmd.cmd_build_attach, record=False, help_text="attach to build logs").add_argument("build_id")
    leaf(build_sub, "cancel", func=build_cmd.cmd_build_cancel, record=True, help_text="cancel a build").add_argument("build_id")
    clean = leaf(build_sub, "clean", func=build_cmd.cmd_build_clean, record=True, help_text="clean build output")
    clean.add_argument("--out", action="store_true")
    clean.add_argument("--ccache", action="store_true")
    clean.add_argument("--confirm")
    leaf(build_sub, "inspect", func=build_cmd.cmd_build_inspect, record=False, help_text="inspect last build").add_argument("build_id", nargs="?")

    cloud = sub.add_parser("cloud", help="AWS cloud lifecycle")
    cloud_sub = cloud.add_subparsers(dest="cloud_command", required=True)
    leaf(cloud_sub, "bootstrap", func=cloud_cmd.cmd_cloud_bootstrap, record=True, help_text="bootstrap Terraform state backend")
    leaf(cloud_sub, "validate", func=cloud_cmd.cmd_cloud_validate, record=False, help_text="validate AWS and Terraform")
    leaf(cloud_sub, "plan", func=cloud_cmd.cmd_cloud_plan, record=False, help_text="Terraform plan")
    up = leaf(cloud_sub, "up", func=cloud_cmd.cmd_cloud_up, record=True, help_text="provision cloud resources")
    up.add_argument("--confirm")
    leaf(cloud_sub, "prepare", func=cloud_cmd.cmd_cloud_prepare, record=True, help_text="prepare the cloud instance")
    leaf(cloud_sub, "sync", func=cloud_cmd.cmd_cloud_sync, record=True, help_text="sync and lock AOSP source on the cloud instance")
    leaf(cloud_sub, "status", func=cloud_cmd.cmd_cloud_status, record=False, help_text="cloud status")
    down = leaf(cloud_sub, "down", func=cloud_cmd.cmd_cloud_down, record=True, help_text="stop or terminate compute")
    down.add_argument("--stop-active-build", action="store_true")
    down.add_argument("--confirm")
    destroy = leaf(cloud_sub, "destroy", func=cloud_cmd.cmd_cloud_destroy, record=True, help_text="destroy cloud resources")
    destroy.add_argument("--include-storage", action="store_true")
    destroy.add_argument("--purge", action="store_true")
    destroy.add_argument("--confirm")
    leaf(cloud_sub, "recommend", func=cloud_cmd.cmd_cloud_recommend, record=False, help_text="optional instance recommendation")

    artifacts = sub.add_parser("artifacts", help="artifact repository")
    artifacts_sub = artifacts.add_subparsers(dest="artifacts_command", required=True)
    leaf(artifacts_sub, "list", func=artifacts_cmd.cmd_artifacts_list, record=False, help_text="list artifacts")
    leaf(artifacts_sub, "inspect", func=artifacts_cmd.cmd_artifacts_inspect, record=False, help_text="inspect an artifact").add_argument("build_id")
    leaf(artifacts_sub, "publish", func=artifacts_cmd.cmd_artifacts_publish, record=True, help_text="publish a build").add_argument("build_id")
    pull = leaf(artifacts_sub, "pull", func=artifacts_cmd.cmd_artifacts_pull, record=True, help_text="pull a build")
    pull.add_argument("build_id")
    pull.add_argument("--force", action="store_true")
    leaf(artifacts_sub, "verify", func=artifacts_cmd.cmd_artifacts_verify, record=False, help_text="verify a build").add_argument("build_id")
    delete = leaf(artifacts_sub, "delete", func=artifacts_cmd.cmd_artifacts_delete, record=True, help_text="delete a build")
    delete.add_argument("build_id")
    delete.add_argument("--confirm")
    prune = leaf(artifacts_sub, "prune", func=artifacts_cmd.cmd_artifacts_prune, record=True, help_text="prune expired builds")
    prune.add_argument("--dry-run", action="store_true")
    prune.add_argument("--confirm")

    device = sub.add_parser("device", help="device operations")
    device_sub = device.add_subparsers(dest="device_command", required=True)
    leaf(device_sub, "detect", func=device_cmd.cmd_device_detect, record=False, help_text="detect devices")
    inspect = leaf(device_sub, "inspect", func=device_cmd.cmd_device_inspect, record=False, help_text="inspect a device")
    inspect.add_argument("--serial")
    unlock = leaf(device_sub, "unlock", func=device_cmd.cmd_device_unlock, record=True, help_text="unlock a device")
    unlock.add_argument("--serial")
    unlock.add_argument("--confirm")
    flash = leaf(device_sub, "flash", func=device_cmd.cmd_device_flash, record=True, help_text="flash a build")
    flash.add_argument("build_id")
    flash.add_argument("--serial")
    flash.add_argument("--confirm")
    verify = leaf(device_sub, "verify", func=device_cmd.cmd_device_verify, record=False, help_text="verify a device")
    verify.add_argument("--serial")

    app = sub.add_parser("app", help="application operations")
    app_sub = app.add_subparsers(dest="app_command", required=True)
    app_list = leaf(app_sub, "list", func=device_cmd.cmd_app_list, record=False, help_text="list packages")
    app_list.add_argument("--serial")
    app_list.add_argument("--filter")
    app_list.add_argument("--namespace", action="store_true")
    app_install = leaf(app_sub, "install", func=device_cmd.cmd_app_install, record=True, help_text="install an APK")
    app_install.add_argument("name")
    app_install.add_argument("--serial")
    app_install.add_argument("--allow-path", action="store_true")
    app_update = leaf(app_sub, "update", func=device_cmd.cmd_app_update, record=True, help_text="update an APK")
    app_update.add_argument("name")
    app_update.add_argument("--serial")
    app_update.add_argument("--allow-path", action="store_true")
    app_uninstall = leaf(app_sub, "uninstall", func=device_cmd.cmd_app_uninstall, record=True, help_text="uninstall a package")
    app_uninstall.add_argument("package")
    app_uninstall.add_argument("--serial")
    app_uninstall.add_argument("--confirm")
    app_launch = leaf(app_sub, "launch", func=device_cmd.cmd_app_launch, record=True, help_text="launch a package")
    app_launch.add_argument("package")
    app_launch.add_argument("--serial")
    app_stop = leaf(app_sub, "stop", func=device_cmd.cmd_app_stop, record=True, help_text="stop a package")
    app_stop.add_argument("package")
    app_stop.add_argument("--serial")
    app_logs = leaf(app_sub, "logs", func=device_cmd.cmd_app_logs, record=False, help_text="stream logcat")
    app_logs.add_argument("package", nargs="?")
    app_logs.add_argument("--serial")

    ui = sub.add_parser("ui", help="Device Manager UI")
    ui_sub = ui.add_subparsers(dest="ui_command", required=True)
    leaf(ui_sub, "install", func=ui_cmd.cmd_ui_install, record=True, help_text="install the Device Manager")
    ui_start = leaf(ui_sub, "start", func=ui_cmd.cmd_ui_start, record=True, help_text="start the Device Manager")
    ui_start.add_argument("--allow-remote", action="store_true")
    leaf(ui_sub, "stop", func=ui_cmd.cmd_ui_stop, record=True, help_text="stop the Device Manager")
    leaf(ui_sub, "status", func=ui_cmd.cmd_ui_status, record=False, help_text="Device Manager status")

    return parser


def _report(exc: LittleOSError, json_mode: bool) -> int:
    if json_mode:
        print(json.dumps(exc.to_dict(), indent=2), file=sys.stderr)
    else:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        if exc.next_action:
            print(f"next: {exc.next_action}", file=sys.stderr)
        log_path = exc.details.get("log_path")
        if log_path:
            print(f"log: {log_path}", file=sys.stderr)
        output = exc.details.get("stderr_tail") or exc.details.get("stdout_tail")
        if output:
            print(str(output).rstrip(), file=sys.stderr)
        print(
            "state: changed" if exc.state_changed else "state: no changes were made",
            file=sys.stderr,
        )
    return exc.exit_code


def _record_and_run(ctx: Any, args: argparse.Namespace) -> int:
    command_path = str(args.command)
    for attribute in (
        "config_command",
        "operations_command",
        "locks_command",
        "host_command",
        "source_command",
        "vendor_command",
        "build_command",
        "cloud_command",
        "artifacts_command",
        "device_command",
        "app_command",
        "ui_command",
    ):
        subcommand = getattr(args, attribute, None)
        if subcommand:
            command_path = f"{args.command} {subcommand}"
            break
    op = ctx.state.create_operation(
        command_path,
        sys.argv[1:],
        effective_config_hash=ctx.config.hash(),
        inputs={"pid": os.getpid()},
    )
    ctx.attach_operation(op)
    op.transition("validating")
    ctx.state.save_operation(op)
    op.transition("running")
    ctx.state.save_operation(op)
    try:
        rc = args.func(ctx)
    except LittleOSError as exc:
        op.status = "interrupted" if exc.code in {"BUILD_LOST"} else "failed"
        op.error_code = exc.code
        op.error_message = exc.message
        op.exit_code = exc.exit_code
        op.finished_at = utc_now()
        ctx.state.save_operation(op)
        raise
    except KeyboardInterrupt:
        op.status = "cancelled"
        op.finished_at = utc_now()
        ctx.state.save_operation(op)
        raise
    if rc == 0:
        op.status = "completed"
        op.exit_code = 0
    else:
        op.status = "failed"
        op.exit_code = rc
    op.finished_at = utc_now()
    ctx.state.save_operation(op)
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    json_mode = bool(getattr(args, "json", False))
    with contextlib.suppress(ValueError, OSError):
        signal.signal(signal.SIGTERM, _term_handler)
    root = repo_root()
    try:
        config = load_config(
            root=root,
            config_path=getattr(args, "config", None),
            profile=getattr(args, "profile", None),
        )
    except LittleOSError as exc:
        return _report(exc, json_mode)
    args._root = root
    args._config = config
    ctx = build_context(args)
    try:
        if getattr(args, "record_operation", False):
            return _record_and_run(ctx, args)
        return args.func(ctx)
    except LittleOSError as exc:
        return _report(exc, ctx.json_mode)
    except KeyboardInterrupt:
        return 143 if _TERMINATED else 130
    finally:
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
