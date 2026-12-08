# LittleOS CLI

Every command accepts `--config PATH` (project configuration), `--profile NAME`
(build profile), `--json` (machine-readable output), `--verbose` and `--log-json`.
Exit codes are defined in `contracts/error-codes.json`.

## Global

| Command | Behaviour |
|---|---|
| `littleos install [--uninstall]` | Create `.venv`, install hashed base requirements, install this checkout editable, create the `littleos` entrypoint. `--uninstall` removes the managed `.venv`. |
| `littleos init [--force]` | Create workspace directories and state, copy the example project, and seed `config/devices/<device.profile>.json` from the neutral template. `--force` backs up existing files. |
| `littleos config validate` | Schema and semantic validation. No mutation. |
| `littleos config show --effective` | Merged, redacted configuration with layer list. |
| `littleos config explain KEY` | Value and supplying layer for a dotted key. |
| `littleos doctor` | PASS/WARN/FAIL/SKIP checks. Exits 12 if any check fails. |
| `littleos plan COMMAND` | Ordered read-only actions, mutations and confirmation phrases. |
| `littleos status` | Workspace, source, builds, artifacts, cloud and devices. |

## Operations and locks

`operations list`, `operations show ID`, `operations resume ID`, `operations
cancel ID`. Resume fails with `OPERATION_NOT_RESUMABLE` unless the record is
marked resumable. `locks list` and `locks clear NAME` inspect and explicitly
clear stale advisory locks.

## Host

`host inspect`, `host prepare [--plan]`, `host verify`, `host cleanup
--cache|--ccache|--out|--logs`.

## Source and vendor

`source sync [--plan] [--discard-local-changes]`, `source status`, `source
verify`, `source lock [--allow-dirty]`, `vendor acquire`, `vendor verify`.

## Build

`build [--local|--remote] [--jobs N] [--plan] [--detach]`, `build status
[BUILD_ID]`, `build logs BUILD_ID [--follow] [--since-offset N]`, `build attach
BUILD_ID`, `build cancel BUILD_ID`, `build clean --out|--ccache`, `build
inspect [BUILD_ID]`.

Local builds attach by default. Remote builds always detach and run as a
systemd unit; `logs`, `attach`, `status` and `cancel` operate over SSM.

## Cloud

`cloud bootstrap`, `cloud validate`, `cloud plan`, `cloud up --confirm PHRASE`,
`cloud prepare`, `cloud sync`, `cloud status`, `cloud down [--stop-active-build
--confirm PHRASE]`, `cloud destroy [--include-storage --purge --confirm
PHRASE]`, and the optional `cloud recommend`.

Destructive phrases are printed by `littleos plan` and by the interactive
prompt. Examples:

- `cloud up development eu-west-2`
- `cloud destroy development`
- `cloud destroy development including storage BUCKET`

## Artifacts

`artifacts list`, `artifacts inspect BUILD_ID`, `artifacts publish BUILD_ID`,
`artifacts pull BUILD_ID [--force]`, `artifacts verify BUILD_ID`, `artifacts
delete BUILD_ID --confirm "delete BUILD_ID"`, `artifacts prune [--dry-run]
[--confirm PHRASE]`.

## Device and applications

`device detect`, `device inspect [--serial S]`, `device unlock [--serial S]`,
`device flash BUILD_ID [--serial S]`, `device verify [--serial S]`.

`app list [--filter TEXT] [--namespace]`, `app install NAME`, `app update NAME`,
`app uninstall PACKAGE`, `app launch PACKAGE`, `app stop PACKAGE`, `app logs
[PACKAGE]`.

`device unlock`, `device flash` and `app uninstall` are interactive only and
fail with `CONFIRMATION_REQUIRED` without a TTY. Other destructive commands fail
closed without the exact `--confirm` phrase.

## Device Manager

`ui install`, `ui start [--allow-remote]`, `ui stop`, `ui status`.

`ui start` issues a per-session token, stores it in
`workspace/state/ui.json` (mode 0600) and passes it to the backend through
`LITTLEOS_UI_TOKEN`. The frontend sends the token in the `X-LittleOS-Token`
header; paste it into Settings. The backend validates `Host`, `Origin` and the
token on non-health routes.
