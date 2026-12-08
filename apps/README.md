# Application workspace

`apps/` is a workspace convention, not a full Android multi-module build
system. Each application may register its package name and APK output path in a
schema-validated manifest:

```json
{
  "name": "example",
  "package": "org.littleos.example",
  "apk": "build/outputs/apk/debug/app-debug.apk"
}
```

The `apk` path is resolved relative to `apps/NAME/`. `littleos app install NAME`
uses this manifest when present, otherwise it looks for a matching APK under
`device_manager.allowed_apk_directories`. The CLI can also install an explicit
APK path without any app build integration.

Paths outside the configured allowed directories are rejected with
`PATH_NOT_ALLOWED`.
