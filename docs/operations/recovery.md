# Recovery runbook

## Interrupted operations

Operation records live in `workspace/state/operations/`. State writes are atomic
and survive process interruption. Inspect with:

```bash
littleos operations list
littleos operations show OPERATION_ID
```

Most workflows are rerunnable. `operations resume` only succeeds when an
operation is explicitly marked resumable; otherwise it fails with
`OPERATION_NOT_RESUMABLE` and the original command should be rerun.

## Stale locks

Locks are advisory `flock` files in `workspace/state/locks/`. If a holder is no
longer alive, inspect and clear explicitly:

```bash
littleos locks list
littleos locks clear device-SERIAL
```

Locks are never cleared silently.

## Lost remote build

A remote build whose systemd unit is inactive, or whose heartbeat is older than
`build.heartbeat_stale_seconds`, is reported `interrupted` with `BUILD_LOST`.
It is never reported as running or succeeded. Logs and state on the workspace
volume are preserved. Re-run the build to produce a new build ID.

## Cancel a build

```bash
littleos build cancel BUILD_ID
```

Cancellation sends SIGTERM, waits `build.cancel_grace_seconds`, then SIGKILL,
and preserves logs and state.

## Artifact integrity

```bash
littleos artifacts verify BUILD_ID
```

Local bundles are verified against `checksums.sha256`. Remote bundles are
verified with uploaded checksums/metadata; mismatches fail with
`ARTIFACT_INTEGRITY_FAILED` and never promote a partial bundle.

## Device stuck busy

The device lock contains the holder operation ID and PID. Verify the holder is
gone, then clear the device lock explicitly:

```bash
littleos locks list
littleos locks clear device-SERIAL
```
