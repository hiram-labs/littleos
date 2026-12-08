---
title: LittleOS — Engineering Specification
version: 1.0
date: 2026-12-06
status: Implementation baseline
---

# 1. Purpose

LittleOS is a configuration-driven platform for developing, building, packaging, deploying and managing a custom AOSP-based Android operating system for tablets.

The system consists of:

1. A command-line interface (CLI) and workflow engine that orchestrates the complete lifecycle.
2. A host preparation and validation subsystem for Linux workstations and cloud build hosts.
3. An AWS infrastructure subsystem managed by Terraform.
4. An AOSP source, vendor-resource and build subsystem, with local and detached remote execution.
5. An artifact repository backed by Amazon S3.
6. A device operations service built around ADB and Fastboot.
7. A local web-based Device Manager for application and device development workflows.
8. An application workspace for future LittleOS educational applications.

This document is the implementation contract for engineering agents. Implement the specified behaviour. If a detail is blocked by missing device-specific facts, implement the generic mechanism and report the exact configuration value or evidence required. Do not invent device build targets, partition layouts, vendor URLs, image names or flashing sequences.

---

# 2. Goals and non-goals

## 2.1 Goals

- A supported Ubuntu host can be prepared through the CLI.
- Builds run locally or on an AWS EC2 build host, detached from the operator's terminal.
- Cloud infrastructure is provisioned and destroyed reproducibly.
- Expensive compute can be stopped without deleting persistent source/cache storage or artifacts.
- Build outputs are checksummed, catalogued in S3 and downloadable on demand.
- Every build is traceable to its configuration, source revisions, toolchain and device profile.
- A device is detected, inspected, flashed and verified through explicit operations.
- Developers install, update, launch, stop and uninstall APKs using the CLI or the UI.
- The Device Manager provides a local, secure UI for common ADB workflows.
- All changeable project, build, device and cloud values are configuration-driven.
- Operations are observable, resumable where safe, testable and idempotent where applicable.

## 2.2 Non-goals for release 1

- Creating a new Android framework, Linux kernel or HAL.
- Guaranteeing that an arbitrary tablet boots generic AOSP.
- Bypassing bootloader locks, OEM restrictions or anti-rollback protections.
- Exposing ADB, Fastboot, the Device Manager or the cloud build host to the public internet.
- Building a child-facing launcher or educational application suite.
- OTA update infrastructure, release signing, release promotion and unattended OTA installation. Extension points are preserved; none of these are claimed as implemented.
- Multi-user SaaS, remote device farms or multi-tenant build orchestration.
- Kubernetes, Docker orchestration, a database server, message broker or microservice architecture.
- Cloud price estimation (optional; see §12.5).

---

# 3. Normative engineering rules

MUST, MUST NOT, SHOULD and MAY are requirements.

1. **Configuration over constants.** Values that vary by project, device, Android release, host, cloud account, region, instance type, storage size, build profile or application MUST be configured, not embedded in scripts.
2. **No invented device facts.** Lunch targets, vendor binary sources, kernel branches, partition names, image lists, unlock commands and flash order come only from a verified device profile.
3. **Safe by default.** Destructive actions require explicit intent and confirmation. A normal build or cloud shutdown MUST NOT erase user data, persistent source storage or S3 artifacts.
4. **Idempotency.** Repeatable setup operations converge to the desired state. Destructive operations are explicit and MUST NOT be silently retried.
5. **Verifiable completion.** Exit code zero alone is insufficient. Each workflow verifies its postconditions before completing.
6. **Traceability.** Every build has an immutable build ID, effective configuration snapshot, source revision manifest, build logs and checksums.
7. **No secrets in source control.** Credentials, signing keys, keystores, access tokens and private SSH keys MUST NOT be committed or written to ordinary project configuration.
8. **Least privilege.** AWS roles and local processes receive only required permissions.
9. **Local-first device security.** ADB/Fastboot access is local. An unauthenticated device-control API MUST NOT bind to a non-loopback interface.
10. **No speculative scaffolding.** No compatibility wrappers, unused abstractions or TODO-driven frameworks.
11. **Small, pinned dependency surface.** Use the Python standard library where practical. A dependency is added only when it materially reduces complexity or improves correctness. Required third-party dependencies are listed in §5.4. All dependencies are pinned with hashed lockfiles.
12. **No silent fallback.** If a configured target, resource, tool or device cannot be validated, fail with an actionable error. Never silently switch Android versions, devices, branches or images.
13. **Shell discipline.** Bash scripts use `set -Eeuo pipefail`, quote expansions, avoid `eval`, and return meaningful non-zero exit codes.
14. **Subprocess discipline.** Commands are invoked with argument arrays, not shell-concatenated strings, except when executing a specifically authored shell script from `scripts/`.
15. **No credentials in logs.** Secret values and sensitive environment variables are redacted.
16. **Tests are hermetic.** Tests MUST NOT require AWS credentials, a physical device or a real AOSP checkout. External integrations use injected adapters and fakes.
17. **Fail closed in non-interactive contexts.** Confirmations that cannot be satisfied non-interactively (§8.12) fail rather than proceed.
18. **Single writer per resource.** Operations that mutate a device, a workspace or a cloud stack acquire the corresponding lock (§10.5) before mutating.

---

# 4. Supported baseline and device gate

## 4.1 Host baseline

- Linux x86_64, Ubuntu 24.04 LTS (initial supported host OS).
- Python 3.12 or newer.
- Bash 5 or newer.
- Git and Google's Repo tool.
- Terraform within the tested range recorded in `.terraform-version` (minimum 1.10, required for native S3 state locking).
- AWS CLI v2.
- ADB/Fastboot platform tools.
- Node.js LTS (version pinned in `.nvmrc`; minimum 22) and npm, required only for Device Manager frontend development/build.

The implementation detects actual versions and fails clearly when outside the supported range. Package names and availability are verified against the target Ubuntu release, not assumed.

## 4.2 Tool provenance

- The Repo launcher is obtained from the configured source at a pinned version and verified against the configured checksum or signature.
- The Terraform binary is verified against the vendor's published checksums (and signature where available) before installation.
- ADB/Fastboot platform tools are obtained from the configured source and verified against a configured checksum, or from the distribution package manager when configured.
- Pinned versions and checksums live in `config/default.json` under `host.tools`. Verification failure is `HOST_DEPENDENCY_MISSING` with a provenance explanation.

## 4.3 Device profile

The platform is device-agnostic and assumes no default target. A device profile must be supplied for the target before a physical build or flash.

The implementation supports device profiles and MUST NOT hardcode any device assumptions into generic build, CLI, Terraform or ADB services.

The following are mandatory device profile values before a physical build:

- Exact device name and codename.
- Exact supported product/lunch target.
- Device tree and kernel source locations and immutable revisions.
- Required proprietary vendor binary package sources, versions and checksums.

Image outputs are optional in the profile: when declared, the build verifies
them; when the list is empty, the build discovers `*.img` files in the product
output directory.

The following are additionally mandatory before a physical flash:

- Required firmware baseline and verification procedure.
- Partition and slot layout, including dynamic/virtual A/B details where applicable.
- Bootloader unlock prerequisites and user-data wipe warning.
- Verified flashing sequence and post-flash verification checks.
- Whether, and how, the device can be returned to a known-good factory state.

The AOSP release/tag/manifest revision and build variant live in project
configuration (`android.*`), not the device profile. The selected build
profile's `android.build_variant` replaces the `-user`, `-userdebug` or `-eng`
suffix of `build.lunch_target`; a target without a variant suffix is rejected
with `BUILD_TARGET_UNVERIFIED`. Profile sections not needed for the current
workflow may be omitted; completeness is checked per purpose.

If these values are not established from authoritative device-specific sources, `source sync` and generic host operations proceed, but device build and flash commands fail closed with `DEVICE_PROFILE_INCOMPLETE`. The CLI MUST NOT infer a lunch target from a codename.

## 4.4 Device acceptance gate

Physical build and flash acceptance requires the purpose-specific device profile
to be complete, with facts established from authoritative, current sources. The
profile is the source of truth for device-specific facts; project configuration
owns the AOSP baseline and build variant. Record evidence, sources and any
go/no-go status in the profile `notes` field.

A no-go or incomplete profile does not block generic host, cloud, artifact or app workflows; it blocks device build and flash acceptance only.

---

# 5. System architecture

## 5.1 Components

### A. CLI and workflow engine

Python package responsible for parsing commands, loading and validating layered JSON configuration, producing the effective configuration, planning operations without changing the system, running workflows and external commands, persisting operation state, logging and reporting, and calling cloud, build, artifact and device services.

### B. Host automation

Bash scripts perform narrow OS-level tasks (installing packages, configuring limits and USB rules, checking tools). Python owns orchestration, validation, state and error handling.

### C. AOSP integration

Uses Google's Repo tool and the AOSP build system as intended. The platform MUST NOT fork or reimplement the AOSP build system. Device-specific files, patches and vendor resources are tracked separately and pinned.

### D. Cloud infrastructure

Terraform manages AWS infrastructure. The CLI invokes Terraform with a controlled working directory and argument list. Terraform does not run AOSP builds.

### E. Remote build runner

The same Python package is installed on the build instance and executes builds as detached systemd units (§9). The operator's CLI communicates with it through SSM.

### F. Artifact storage

S3 is the canonical durable repository for completed build bundles and metadata. EBS is working storage for source checkout, ccache and temporary build output.

### G. Device service

A single shared Python service wraps ADB and Fastboot. CLI and UI both call it. The UI MUST NOT assemble ADB commands.

### H. Device Manager

Local React UI with a lightweight Python FastAPI backend exposing a constrained API to the shared device service and streaming logs/events to the browser.

## 5.2 Dependency direction

- CLI commands call workflow/service modules.
- Workflows call host, source, build, cloud, artifact and device services.
- Services use subprocess adapters and filesystem abstractions.
- Device Manager API calls the same device service as the CLI.
- Frontend calls only the Device Manager API.
- Terraform is invoked by the cloud service and never calls back into the CLI.
- AOSP build scripts do not depend on the Device Manager.

No circular dependencies. No business logic duplicated between CLI and UI.

## 5.3 Shared contracts

Machine-readable contracts are authoritative and live under `contracts/` (§6):

| Contract | Purpose |
|---|---|
| `project.schema.json` | Project configuration |
| `device-profile.schema.json` | Device profile |
| `build-manifest.schema.json` | Build manifest (§12.2) |
| `catalogue-entry.schema.json` | Catalogue entry (§12.4) |
| `state.schema.json`, `operation.schema.json`, `build-record.schema.json`, `cloud-state.schema.json`, `source-lock.schema.json` | Persistent state (§10) |
| `cli-output/*.schema.json` | `--json` output per command |
| `error-codes.json` | Error codes, exit codes, categories |
| `device-api.openapi.json` | Device Manager API |
| `terraform-outputs.schema.json` | Terraform output names/types the cloud adapter consumes |

Contract changes are made in `contracts/` first; implementations follow.

## 5.4 Required third-party dependencies

| Dependency | Reason |
|---|---|
| `jsonschema` | JSON Schema Draft 2020-12 validation |
| `fastapi`, `uvicorn` | Device Manager backend (backend package only) |
| `boto3` | S3 operations, only if the AWS CLI adapter cannot satisfy §12.3 integrity requirements; otherwise use the AWS CLI |

Dev-time: `pytest`, `ruff`, `mypy`. Frontend: React, TypeScript, Vite, Vitest. Any further dependency requires an explicit recorded decision.

Lockfiles: hashed Python lockfiles in `requirements/` generated at development time and installed with `--require-hashes`; `package-lock.json` for the frontend. Installation never resolves unpinned versions.

---

# 6. Repository structure

```text
littleos/
├── littleos                         # executable development entrypoint
├── pyproject.toml
├── README.md
├── LICENSE
├── .gitignore
├── .editorconfig
├── .terraform-version
├── .nvmrc
├── .github/workflows/ci.yml         # runs all quality gates (§16.4)
│
├── contracts/                       # authoritative schemas (§5.3)
│   ├── cli-output/
│   └── ...
│
├── docs/
│   ├── device-playbook.md
│   ├── operations/                  # runbooks (bootstrap, recovery)
│   └── cli.md
│
├── requirements/                    # hashed Python lockfiles
│
├── config/
│   ├── default.json
│   ├── project.example.json
│   ├── devices/
│   │   └── device.example.json
│   └── profiles/
│       ├── development.json
│       ├── minimal.json
│       └── production.json
│
├── cli/
│   └── littleos/
│       ├── __init__.py
│       ├── main.py
│       ├── config.py
│       ├── context.py
│       ├── state.py
│       ├── locks.py
│       ├── executor.py
│       ├── logging.py
│       ├── errors.py
│       ├── confirm.py
│       ├── commands/
│       ├── workflows/
│       ├── host/
│       ├── source/
│       ├── build/
│       ├── cloud/
│       ├── artifacts/
│       └── device/
│
├── scripts/
│   ├── host/
│   ├── android/
│   ├── cloud/                       # instance-side scripts run via SSM
│   └── device/
│
├── infrastructure/
│   └── aws/
│       ├── bootstrap/               # state bucket (§11.3)
│       ├── versions.tf
│       ├── providers.tf
│       ├── variables.tf
│       ├── main.tf
│       ├── outputs.tf
│       ├── modules/
│       │   ├── network/
│       │   ├── build-storage/
│       │   ├── build-instance/
│       │   ├── artifact-bucket/
│       │   ├── budget/
│       │   └── iam/
│       └── environments/
│           └── development/
│
├── device-manager/
│   ├── backend/
│   │   ├── pyproject.toml
│   │   └── littleos_device_api/
│   └── frontend/
│       ├── package.json
│       ├── package-lock.json
│       └── src/
│
├── apps/
│   ├── README.md
│   └── .gitkeep
│
├── resources/
│   ├── manifests/
│   ├── patches/
│   └── device/
│
├── templates/
│   ├── product/
│   ├── overlays/
│   ├── init/
│   └── permissions/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   └── fixtures/
│
└── workspace/                       # generated; gitignored
    ├── android/
    ├── vendor/
    ├── out/
    ├── artifacts/
    ├── cache/
    ├── logs/
    ├── state/
    └── terraform/
```

`workspace/` is runtime data and MUST be gitignored. Terraform state, plan files and generated secrets MUST also be excluded from source control.

---

# 7. Configuration contract

## 7.1 Files and precedence

Later sources override earlier ones:

1. Built-in defaults (`config/default.json`).
2. Project configuration (`config/project.json`, or explicit `--config` path).
3. Selected device profile.
4. Selected build profile.
5. Environment overrides using documented `LITTLEOS_...` variables.
6. Explicit CLI flags.

`config explain` shows the source of each overridden value. `config show --effective` prints the merged result with secrets redacted.

Objects merge recursively. Arrays are replaced whole. `null` means explicitly unset and is distinct from a missing property.

## 7.2 Validation

- Validate against JSON Schema Draft 2020-12, then perform semantic validation.
- Reject unknown keys except within explicitly declared extension maps.
- Validate types, enums, required fields, paths and cross-field constraints.
- Error messages include the JSON path, invalid value (redacted if sensitive), expected value and remediation.
- Never silently coerce strings to numbers or booleans.

## 7.3 Project configuration

Structural example. Device-specific and account-specific values are supplied and verified before use.

```json
{
  "schema_version": 1,
  "project": {
    "name": "littleos",
    "workspace": "./workspace",
    "timezone": "UTC"
  },
  "host": {
    "supported_os": ["ubuntu-24.04"],
    "minimum_ram_gb": 64,
    "recommended_ram_gb": 128,
    "minimum_free_disk_gb": 500,
    "build_jobs": 0,
    "package_manager": "apt",
    "usb_access": {
      "install_udev_rules": true,
      "group": "plugdev"
    }
  },
  "android": {
    "platform": "aosp",
    "manifest_url": "https://android.googlesource.com/platform/manifest",
    "manifest_branch": null,
    "manifest_revision": null,
    "source_directory": "workspace/android",
    "build_variant": "userdebug",
    "ccache": {
      "enabled": true,
      "directory": "workspace/cache/ccache",
      "max_size_gb": 100
    }
  },
  "source": {
    "strict_verify": true,
    "sync_retries": 3,
    "sync_retry_backoff_seconds": 30
  },
  "device": {
    "profile": "device"
  },
  "cloud": {
    "provider": "aws",
    "enabled": false,
    "region": "eu-west-2",
    "environment": "development",
    "instance_type": "m6i.8xlarge",
    "ami_id": null,
    "ami_owner": "099720109477",
    "ami_name_filter": "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*",
    "root_volume_gb": 100,
    "workspace_volume": {
      "size_gb": 1000,
      "type": "gp3",
      "iops": null,
      "throughput_mibps": null
    },
    "availability_zone": null,
    "subnet_id": null,
    "network": {
      "mode": "create",
      "egress": "nat_gateway",
      "s3_gateway_endpoint": true
    },
    "artifact_bucket": null,
    "instance_role_name": null,
    "use_ssm": true,
    "public_ip": false,
    "spot": false,
    "down_mode": "stop",
    "idle_shutdown_minutes": 60,
    "budget_monthly_usd": null,
    "terraform_backend": {
      "bucket": null,
      "key": null,
      "region": null,
      "kms_key_id": null
    },
    "ebs_snapshots": {
      "enabled": false
    }
  },
  "build": {
    "heartbeat_interval_seconds": 30,
    "heartbeat_stale_seconds": 180,
    "cancel_grace_seconds": 60,
    "log_chunk_bytes": 65536
  },
  "artifacts": {
    "retention_days": 365,
    "upload_logs": true,
    "upload_build_metadata": true,
    "checksum_algorithm": "sha256",
    "sse": {
      "type": "s3",
      "kms_key_id": null
    },
    "object_lock": {
      "enabled": false,
      "mode": null,
      "retention_days": null
    },
    "multipart_threshold_mb": 64
  },
  "signing": {
    "key_reference": null
  },
  "device_manager": {
    "enabled": true,
    "host": "127.0.0.1",
    "port": 8765,
    "allowed_origin": "http://127.0.0.1:5173",
    "allow_wireless_adb": false,
    "adb_path": null,
    "fastboot_path": null,
    "allowed_apk_directories": ["workspace/apps", "workspace/artifacts"],
    "log_retention_days": 7,
    "screenshot_retention_days": 7,
    "max_log_buffer_kb": 1024
  },
  "apps": {
    "namespace": "org.littleos",
    "protected_packages": []
  },
  "deployment": {
    "require_confirmation": true,
    "allow_bootloader_unlock": false,
    "allow_data_wipe": false
  }
}
```

Null `cloud.ami_id` and `android.manifest_revision` are intentional placeholders. Cloud defaults supply a documented instance type and Ubuntu Noble AMI; account-specific bucket names and the availability zone are derived deterministically unless overridden. The implementation MUST NOT guess a cheapest or fastest AWS instance. `littleos cloud recommend` is optional, MUST calculate recommendations only from configured requirements and identified, timestamped AWS data, and is not a prerequisite for release 1.

## 7.4 Key semantics

- `cloud.ami_id`: concrete AMI ID, or null with `cloud.ami_owner` plus the default or configured name filter resolved deterministically at plan time; the resolved ID is recorded in cloud state.
- `cloud.down_mode`: `stop` or `terminate`. `terminate` preserves the persistent workspace volume (§11.2). When `cloud.spot` is true, the Spot request is persistent with interruption behaviour `stop`; configurations that cannot preserve the workspace volume are rejected.
- `cloud.network.mode`: `create` provisions a private build network; `existing` uses `cloud.subnet_id`. `cloud.network.egress` is `nat_gateway` or `existing` (egress already provided).
- `cloud.availability_zone`: when `network.mode` is `create`, uses the configured value or defaults to `<region>a`; derived from the subnet when `existing`. The workspace volume and instance share one AZ.
- `cloud.artifact_bucket`: explicit name or the derived `littleos-artifacts-<account>-<region>-<environment>`; globally unique.
- `cloud.terraform_backend.bucket`: explicit name or the derived `littleos-tfstate-<account>-<region>`; bootstrap creates it. The key defaults to `<project>/<environment>/terraform.tfstate`.
- `cloud.idle_shutdown_minutes`: instance-side idle auto-stop (§11.5); `0` disables.
- `device_manager.allow_wireless_adb`: when `false`, wireless ADB pairing/connect operations are rejected and TCP-transport devices are listed as `wireless-disallowed` and not operable. When `true`, wireless devices appear explicitly labelled as wireless and the opt-in is recorded in the operation log.
- `source.strict_verify`: when `true`, `source verify` fails on any drift from the lock.
- `signing.key_reference`: a secure local path or secret-provider reference, never key material.
- `apps.protected_packages`: package names that `app uninstall` refuses, in addition to system packages.

## 7.5 Profiles

- `development`: `userdebug`, verbose build logs, development app install workflows.
- `minimal`: smallest supported system configuration, only where the selected product/device build supports it.
- `production`: `user` build variant, `source.strict_verify: true`, clean locked source required, complete verified device profile and verified vendor inputs required. Release signing is a non-goal: production builds use the AOSP-provided keys and the manifest records `release_signed: false`. The profile makes no claim of release readiness.

Profiles contain no credentials and override only documented configuration keys.

## 7.6 Secrets

- AWS IAM role credentials on EC2; the standard AWS credential chain/profile locally.
- No AWS secret keys in JSON.
- Signing keys are supplied through a secure local path or secret provider; never copied into artifacts or logs.
- Device unlock confirmation and signing-key availability are separate concerns.

---

# 8. CLI command contract

The executable is `littleos`, built with Python `argparse`. Every command supports `--config PATH`, `--json` where output is machine-readable, and `--verbose` where applicable.

## 8.1 Global commands

- `littleos install` — Install the CLI into an isolated virtual environment (stdlib `venv`, hashed lockfile) and create an executable entrypoint. Safe to rerun. Never uses `sudo pip`. From a source checkout, installs that checkout in editable mode. `--uninstall` is provided only if clean removal is safe.
- `littleos init` — Create project configuration from templates, workspace directories and state files. Refuses to overwrite existing user configuration unless `--force`; `--force` backs up overwritten files.
- `littleos config validate` — Schema and semantic validation. No mutations.
- `littleos config show --effective` — Merged effective configuration, secrets redacted.
- `littleos config explain KEY` — Effective value and supplying layer.
- `littleos doctor` — Host, configuration, source, cloud and device checks. Each check reports `PASS`, `WARN`, `FAIL` or `SKIP` with a concise reason and remediation. A missing optional device is not a host failure. Cloud checks include EC2 vCPU service-quota sufficiency for the configured instance type.
- `littleos plan COMMAND` — Resolve a command into ordered actions, preconditions, mutations and expected outputs. Performs no mutations.
- `littleos status` — Summarise workspace, source sync, last build (local and remote), artifacts, cloud instance and connected device without changing state.

## 8.2 Operation commands

- `littleos operations list` — Recent operations with ID, command, status and timestamps.
- `littleos operations show OPERATION_ID` — Full operation record and log path.
- `littleos operations resume OPERATION_ID` — Resume only when the operation record states `resumable: true`; otherwise fails with `OPERATION_NOT_RESUMABLE`.
- `littleos operations cancel OPERATION_ID` — Request cancellation per §10.6.

## 8.3 Host commands

- `littleos host inspect` — Read-only inventory: OS, architecture, CPU count, RAM, filesystem free bytes/inodes, Python, Java, Git, Repo, ADB, Fastboot, Terraform, AWS CLI, Node.js and required tools.
- `littleos host prepare` — Installs configured AOSP dependencies via the supported package manager. Requires Ubuntu 24.04 in release 1. Shows the package plan before installation. Requires elevated privileges only for package installation and system configuration. Installs udev rules and group membership for ADB/Fastboot USB access when `host.usb_access.install_udev_rules` is true, reporting that a re-login may be required. Avoids unrelated system changes. Records installed tool versions. Safe to rerun. Verifies all postconditions.
- `littleos host verify` — Verifies packages, tool versions and provenance, RAM, disk, filesystem, configured limits and USB access rules. Non-zero if mandatory checks fail.
- `littleos host cleanup` — Removes only LittleOS-managed temporary files and caches explicitly selected by the user. Never removes source, EBS volumes, artifacts or user files by default.

## 8.4 Source commands

- `littleos source sync` — Requires manifest URL and an explicitly configured immutable revision or branch. Initialises Repo if absent. Syncs using configured jobs and retry policy. Preserves a sync log. Records the manifest commit and every project revision. Verifies checkout completeness. Never overwrites local modifications without `--discard-local-changes`. Supports `--plan`.
- `littleos source status` — Manifest revision, project revisions, dirty projects, sync completeness.
- `littleos source verify` — Compares the checkout with the lock. Fails on drift when `source.strict_verify` is true.
- `littleos source lock` — Writes a deterministic source lock manifest. Requires a clean tree unless `--allow-dirty`; dirty state is recorded.

## 8.5 Vendor commands

- `littleos vendor acquire` — Uses only configured, verified device resource sources. Supports official OEM binary packages and documented extraction scripts. Records source URL, version, licence/source notice and SHA-256. Verifies checksums before extraction. Never bypasses authentication or licence restrictions. Never commits proprietary blobs. Fails if a required resource lacks an authoritative source or checksum. Keeps files under `workspace/vendor`.
- `littleos vendor verify` — Verifies required resources, versions, checksums and expected extracted paths against the device profile.

## 8.6 Build commands

- `littleos build` — Resolves device and build profiles. Requires a complete device profile. Verifies source and vendor inputs. Determines the product target only from verified configuration. Invokes AOSP environment setup and build tools via argument arrays or a controlled Bash script. Executes locally (`--local`) or on the cloud instance (`--remote`, §9). Captures stdout/stderr and command metadata. Records elapsed time, exit status, source lock hash and effective configuration hash. Verifies expected outputs from the device profile. On success, generates the build manifest and `checksums.sha256` (§12.2) inside the build record. Never runs `make clean` or deletes output by default. Supports `--jobs N` (overrides configuration for that run only), `--local`, `--remote`, `--profile NAME`, `--plan`, and `--detach` (remote builds always detach; local builds attach by default).
- `littleos build status [BUILD_ID]` — State, heartbeat age, and phase of a local or remote build.
- `littleos build logs BUILD_ID [--follow] [--since-offset N]` — Fetches or follows build logs by byte offset (§9.3).
- `littleos build attach BUILD_ID` — Reattaches to a running build's log stream; detaching does not stop the build.
- `littleos build cancel BUILD_ID` — Stops a running build per §10.6.
- `littleos build clean` — Requires explicit scope `out`, `ccache` or both. Displays affected paths and requires confirmation. Never deletes source or artifacts.
- `littleos build inspect` — Last build metadata, logs and discovered images.

## 8.7 Cloud commands

- `littleos cloud bootstrap` — Creates the Terraform state backend (§11.3). Idempotent; verifies versioning, encryption, public-access block and locking support.
- `littleos cloud validate` — Checks AWS identity, region, Terraform version and provenance, configuration completeness, required permissions, service quotas and Terraform formatting/validation. No provisioning.
- `littleos cloud plan` — Terraform init/validate/plan with resource-change display. No apply.
- `littleos cloud up` — Requires explicit cloud enablement and configured region, instance type, AMI, volume sizes, networking and bucket. Runs the Terraform plan. Displays cost-relevant resource changes (§11.4). Requires confirmation before apply. Waits for EC2 readiness and SSM availability. Verifies instance identity and attached persistent volume. Never exposes public SSH or ADB. Persists resource identifiers in Terraform outputs and runtime state.
- `littleos cloud prepare` — Uses SSM to install the configured AOSP build packages, Repo, AWS CLI, the pinned LittleOS runner and idle-shutdown agent, create the dedicated non-root build user, mount persistent workspace storage and write the redacted configuration snapshot. Places no long-lived credentials on the instance.
- `littleos cloud sync` — Uses SSM to run `source sync`, `vendor acquire`, `vendor verify` and `source lock` on the instance, then copies the lock into local state. This is the source/vendor preparation path for remote builds; no local AOSP checkout is required.
- `littleos cloud status` — Terraform outputs, EC2 state, SSM readiness, attached volumes, storage configuration, active build units and idle-shutdown state.
- `littleos cloud down` — Stops or terminates compute according to `cloud.down_mode`. Refuses with `CLOUD_BUILD_ACTIVE` when a build unit is running unless `--stop-active-build` is supplied. Preserves EBS volumes and Terraform-managed durable resources. Does not destroy S3 buckets, networking or IAM needed for restart. Reports ongoing storage and network costs.
- `littleos cloud destroy` — Runs a Terraform destroy plan and requires explicit confirmation. Persistent storage and artifact bucket destruction require `--include-storage`, display of exact identifiers and typed confirmation. S3 bucket deletion fails when non-empty unless a separate explicit purge option is given. Purge is never the default.
- `littleos cloud recommend` — Optional (§7.3).

## 8.8 Artifact commands

- `littleos artifacts list` — Build IDs, device, Android release, variant, timestamp, status and S3 location.
- `littleos artifacts inspect BUILD_ID` — Build metadata and available files.
- `littleos artifacts publish BUILD_ID` — Validates that the build succeeded and that the manifest and checksums exist. Verifies local files against the manifest. Uploads images, logs, metadata, manifest and checksums to the configured S3 prefix. Verifies uploaded objects (§12.3). Publishes the catalogue entry only after all uploads verify. Never overwrites an existing build ID (§12.4). For remote builds, publish executes on the build instance by default.
- `littleos artifacts pull BUILD_ID` — Downloads to a temporary directory, verifies all checksums, then atomically promotes to the local artifact directory. Does not overwrite an existing build directory unless `--force`, which backs up the existing directory.
- `littleos artifacts verify BUILD_ID` — Verifies remote or local bundle integrity against its manifest.
- `littleos artifacts delete BUILD_ID` — Requires confirmation and the exact build ID. Retention is applied only through the explicit maintenance command `littleos artifacts prune`, never as a side effect of another command.

## 8.9 Device commands

- `littleos device detect` — Enumerates ADB and Fastboot devices: serial, state, model, product, codename, Android version and build fingerprint where accessible. Never selects a device implicitly when more than one is connected.
- `littleos device inspect` — Read-only properties, battery, storage, display, packages and bootloader state.
- `littleos device unlock` — Disabled unless the device profile explicitly enables the verified unlock procedure. Shows OEM and data-wipe warnings. Requires typed confirmation containing the device serial. Interactive only. Never runs as part of another workflow.
- `littleos device flash BUILD_ID` — Requires exactly one selected device or explicit serial. Acquires the device lock (§10.5). Verifies device codename/product against build metadata. Verifies profile completeness and artifact checksums. Verifies bootloader state and preconditions. Resolves image-to-partition mapping from the device profile. Displays every command and partition to be written. Requires typed confirmation including device serial and build ID. Interactive only. Executes only the configured verified flashing strategy. Captures complete logs. Stops immediately on first failure. Never improvises fallback commands or flashes unknown images. Does not reboot automatically unless the profile configures and verifies the final step.
- `littleos device verify` — Checks boot completion, expected build fingerprint, Android version, device identity and configured post-flash checks. Reports failures without attempting repair.

## 8.10 Application commands

- `littleos app list` — Lists packages, optionally filtered by `apps.namespace`.
- `littleos app install NAME` — Resolves the APK from the application build output or an explicit path (restricted to `allowed_apk_directories` unless `--allow-path` is supplied explicitly), verifies package metadata, installs to the selected device and verifies the installed version.
- `littleos app update NAME` — Installs a compatible update and verifies the version. Does not uninstall first unless configured; preserves app data.
- `littleos app uninstall PACKAGE` — Requires the exact package name and confirmation. Refuses system packages and `apps.protected_packages`.
- `littleos app launch PACKAGE` — Resolves the launchable activity and starts it.
- `littleos app stop PACKAGE` — Force-stops the package.
- `littleos app logs PACKAGE` — Streams filtered logcat output.

## 8.11 UI commands

- `littleos ui install` — Installs the Device Manager backend into an isolated environment and builds the frontend production bundle. Safe to rerun.
- `littleos ui start` — Starts the backend per `device_manager` configuration; refuses non-loopback binding without explicit opt-in and authentication.
- `littleos ui stop` — Stops the running backend.
- `littleos ui status` — Reports backend health, bind address and port.

## 8.12 Confirmation and non-interactive policy

- Interactive confirmations read from a TTY.
- `device unlock`, `device flash` and `app uninstall` against a device are interactive only; without a TTY they fail with `CONFIRMATION_REQUIRED`.
- For other confirmed operations (`cloud up`, `cloud destroy`, `build clean`, `artifacts delete`, `cloud down --stop-active-build`), automation supplies `--confirm "EXACT PHRASE"`, where the phrase is the exact text the interactive prompt would require and is printed by `plan`. A generic `--yes` does not exist.
- Without a TTY and without a matching `--confirm`, the command fails closed with `CONFIRMATION_REQUIRED` and mutates nothing.
- `deployment.require_confirmation: false` is rejected for destructive operations.

## 8.13 Exit codes

Every error code in `contracts/error-codes.json` maps to exactly one exit code.

| Exit | Meaning | Error codes |
|---|---|---|
| 0 | Success | — |
| 1 | Unexpected internal failure | `INTERNAL_ERROR` |
| 2 | Usage error | argument parsing failures |
| 3 | Configuration | `CONFIG_INVALID`, `CONFIG_INCOMPLETE`, `STATE_VERSION_UNSUPPORTED`, `PATH_NOT_ALLOWED` |
| 4 | Host | `HOST_UNSUPPORTED`, `HOST_DEPENDENCY_MISSING`, `HOST_RESOURCES_INSUFFICIENT` |
| 5 | Source/vendor | `SOURCE_SYNC_FAILED`, `SOURCE_DIRTY`, `VENDOR_RESOURCE_MISSING`, `VENDOR_CHECKSUM_MISMATCH` |
| 6 | Build | `DEVICE_PROFILE_INCOMPLETE`, `BUILD_TARGET_UNVERIFIED`, `BUILD_FAILED`, `BUILD_OUTPUT_MISSING`, `BUILD_LOST` |
| 7 | Cloud | `AWS_AUTH_FAILED`, `AWS_PERMISSION_DENIED`, `TERRAFORM_BACKEND_MISSING`, `TERRAFORM_PLAN_FAILED`, `CLOUD_INSTANCE_NOT_READY`, `CLOUD_QUOTA_INSUFFICIENT`, `CLOUD_BUILD_ACTIVE` |
| 8 | Artifact | `ARTIFACT_INTEGRITY_FAILED`, `ARTIFACT_EXISTS` |
| 9 | Device | `DEVICE_NOT_FOUND`, `MULTIPLE_DEVICES`, `DEVICE_MISMATCH`, `DEVICE_BUSY`, `BOOTLOADER_LOCKED`, `FLASH_PRECONDITION_FAILED`, `FLASH_FAILED`, `ADB_COMMAND_FAILED` |
| 10 | Confirmation | `CONFIRMATION_REQUIRED`, `CONFIRMATION_DECLINED` |
| 11 | Operation | `OPERATION_NOT_FOUND`, `OPERATION_NOT_RESUMABLE` |
| 12 | Doctor reported FAIL checks | — |
| 130 | Interrupted by SIGINT | — |
| 143 | Terminated by SIGTERM | — |

---

# 9. Remote build execution

Remote builds run for hours and MUST NOT depend on a live operator connection.

## 9.1 Detached execution

- `cloud prepare` installs the configured AOSP build packages, Repo, AWS CLI, and the LittleOS runner (the pinned CLI package) on the instance for the dedicated non-root build user.
- `cloud sync` creates the AOSP checkout on the persistent volume, acquires and verifies vendor resources, locks source revisions, and copies the lock to the operator. Remote builds require this lock; they do not require a local checkout.
- `build --remote` sends a run request through SSM. The instance starts the build as a transient systemd unit named `littleos-build-BUILD_ID` running as the build user. The unit outlives the SSM session.
- Only one build unit may run per instance. A second start fails with `CLOUD_BUILD_ACTIVE`.
- The runner executes the same build workflow as local builds (`build --local`) with the build ID assigned by the CLI.

## 9.2 State on the instance

- Build record, operation record, heartbeat and logs live on the persistent workspace volume under `workspace/state`, `workspace/logs`, following §10.
- The runner updates a heartbeat file every `build.heartbeat_interval_seconds`.
- A build whose unit is inactive without a terminal status, or whose heartbeat is older than `build.heartbeat_stale_seconds`, is reported `interrupted` with error `BUILD_LOST`. It is never reported as running or succeeded.
- `build status` reads the instance state through SSM and mirrors a copy to local `workspace/state/builds/` for reference. The instance record is authoritative for remote builds.

## 9.3 Log access

- `build logs` and `build attach` fetch logs by byte offset in chunks of at most `build.log_chunk_bytes` through SSM. Responses include the next offset; the client resumes from it. Following polls with bounded backoff.
- Detaching or losing connectivity never affects the running build.

## 9.4 Cancellation

`build cancel` sends SIGTERM to the unit, waits `build.cancel_grace_seconds`, then SIGKILL, marks the build `cancelled`, and preserves logs and state.

## 9.5 Publish location

A remote build's artifact bundle is published from the instance using the instance role, so large images never transit the operator's machine. `artifacts pull` downloads to the local host afterwards.

## 9.6 Lifecycle interaction

`cloud down` refuses to stop an instance with an active build unit (§8.7). Idle-shutdown (§11.5) never stops an instance with an active build unit.

---

# 10. Persistent state and operation model

JSON files, no database.

## 10.1 State files

```text
workspace/state/
├── state.json
├── operations/
│   └── OPERATION_ID.json
├── builds/
│   └── BUILD_ID.json
├── locks/
│   ├── workspace.lock
│   ├── cloud.lock
│   └── device-SERIAL.lock
├── source-lock.json
└── cloud.json
```

## 10.2 Atomic writes

All state writes:

1. Write to a temporary file in the same directory.
2. Flush and fsync the file.
3. Atomically replace the destination.
4. fsync the parent directory where practical.
5. Hold the relevant process lock (§10.5).

State files carry a schema version. Unsupported future versions are rejected with `STATE_VERSION_UNSUPPORTED`. Explicit migration is provided only when a real schema change occurs.

## 10.3 Operation record

Each operation records:

- Unique operation ID.
- Command and normalised arguments.
- Start/end timestamps in UTC.
- Status: `pending`, `validating`, `running`, `verifying`, `completed`, `failed`, `cancelled`, `interrupted`.
- Effective configuration hash.
- Input references and output paths.
- Exit code.
- Log path.
- Error code and concise failure reason.
- `resumable`: whether the operation is safe to resume.

An operation is marked `resumable: true` only if its workflow defines explicit checkpoints and safe restart semantics.

## 10.4 Dependency invalidation

Dependencies are explicit:

- Host toolchain change invalidates host verification and downstream build eligibility.
- Manifest revision change invalidates source verification, vendor compatibility verification, build and package.
- Device profile change invalidates vendor verification, build, flash eligibility and device verification.
- Build profile change invalidates build and package, not source sync.
- S3 destination change does not invalidate a completed local build.

Invalidated outputs are marked stale and never deleted automatically.

## 10.5 Locks

Locks are advisory file locks (`flock`) with the holder's operation ID and PID recorded.

- `workspace.lock`: held by operations that mutate source, vendor, out or state.
- `cloud.lock`: held by operations that run Terraform apply/destroy or change instance lifecycle.
- `device-SERIAL.lock`: held by any operation that mutates or flashes that device, including CLI commands and Device Manager API mutations. Both CLI and API use the same lock implementation and directory. Contention fails fast with `DEVICE_BUSY` identifying the holder.
- Stale locks (holder PID not alive) are reported and cleared only by an explicit command, never silently.

## 10.6 Cancellation and signals

- Handle SIGINT/SIGTERM.
- Stop launching new steps.
- Terminate child processes cleanly (SIGTERM, then SIGKILL after a grace period).
- Preserve logs and state.
- Mark the operation `cancelled` or `interrupted`.
- Never automatically retry destructive operations.

---

# 11. Workflow execution engine

A small workflow abstraction, not a general DAG framework. Each step defines:

- Stable step ID.
- Read-only precondition check.
- Action.
- Postcondition verification.
- Inputs/outputs.
- Whether it mutates host, cloud, workspace or device.
- Retry policy.
- Resume policy.

`plan` executes only precondition and planning functions. It MUST NOT create directories, initialise Terraform, download files, change permissions or alter devices.

---

# 12. AWS, Terraform and artifacts

## 12.1 Infrastructure resources

Minimum AWS resources:

- EC2 build instance, from a launch template or equivalent reusable resource.
- EBS root volume.
- Separate persistent EBS workspace volume (type, IOPS and throughput configurable).
- S3 artifact bucket.
- IAM instance role and least-privilege policies.
- Security group with no public inbound management ports.
- Network: an existing VPC/subnet when configured; otherwise a minimal private network.
- Egress for the private network: NAT gateway or equivalent (required for Google source hosts, package repositories and SSM) unless provided by the existing network; an S3 gateway endpoint when `cloud.network.s3_gateway_endpoint` is true; SSM interface endpoints optional.
- SSM managed-instance capability.
- AWS Budgets alarm when `cloud.budget_monthly_usd` is set.
- Optional encrypted EBS snapshots.

Security requirements:

- Encryption at rest for EBS and S3.
- S3 Block Public Access, versioning and server-side encryption (SSE-S3 by default; SSE-KMS when `artifacts.sse` configures it).
- TLS-only bucket policy.
- IMDSv2 required on the instance (`http_tokens = required`).
- Lifecycle configuration only when explicitly configured.

## 12.2 Compute lifecycle

- Instance type, region, AMI, disk sizes, Spot preference and `down_mode` are configuration values.
- Ubuntu LTS x86_64 AMI compatible with the configured toolchain; AMI ID is pinned or resolved deterministically and recorded.
- The persistent workspace volume survives instance stop and termination.
- The instance and workspace volume share one availability zone; Terraform validates this.
- Mount by filesystem UUID, not device name.
- Verify mount ownership and available capacity before build.
- Builds run as a dedicated non-root user.
- Access only through SSM Session Manager; no public SSH ingress.
- ADB is never forwarded through the cloud host.

## 12.3 Terraform safety and state backend

- Pin Terraform and provider versions.
- State is stored remotely in an S3 backend with native S3 lockfile locking, encrypted and access-restricted. State is never stored in the repository.
- `littleos cloud bootstrap` creates the state bucket (versioning, encryption, Block Public Access, TLS-only policy) using a local, throwaway bootstrap configuration whose own state is recorded in `workspace/terraform/bootstrap/` and documented in `docs/operations/`. The state bucket is separate from the artifact bucket.
- `plan` precedes every apply and destroy; plan output and logs are preserved.
- `cloud down` never runs `terraform destroy`.
- Destroy requires explicit confirmation.
- Unmanaged resources are never imported or deleted automatically.

## 12.4 Cost visibility

Before `cloud up`, display: instance type, estimated vCPU/RAM if known, EBS sizes, region, Spot/on-demand choice, NAT gateway presence (hourly and per-GB charges), data-transfer notes, idle-shutdown setting, and a warning that actual AWS prices vary. Never invent an exact cost. Any price-estimate integration is optional and MUST identify its data source and timestamp.

## 12.5 Cost guardrails

- Idle auto-stop: an instance-side agent stops the instance after `cloud.idle_shutdown_minutes` with no active build unit and no active SSM session. `0` disables it. `cloud status` reports its state.
- Budget alarm: when `cloud.budget_monthly_usd` is set, Terraform provisions an AWS Budgets alarm with notification target configuration.
- `doctor` and `cloud validate` check vCPU service quotas for the configured instance family.

## 12.6 S3 object layout

```text
s3://BUCKET/
└── projects/PROJECT/
    ├── builds/DEVICE/ANDROID_RELEASE/BUILD_ID/
    │   ├── manifest.json
    │   ├── checksums.sha256
    │   ├── images/
    │   ├── logs/
    │   └── metadata/
    ├── releases/
    ├── indexes/
    └── tooling/                     # pinned runner packages for instances
```

## 12.7 Build IDs

Immutable build IDs combine a UTC timestamp and a random unique suffix, e.g. `20261206T101500Z-a1b2c3d4`.

## 12.8 Build manifest

Generated by the build workflow on success (§8.6), conforming to `build-manifest.schema.json`. It includes:

- Manifest schema version.
- Build ID and project.
- Device codename and product target.
- Android release/tag and manifest revision.
- All source project revisions.
- Device profile hash.
- Effective configuration hash.
- Build variant, profile and command parameters.
- `release_signed` flag (§7.5).
- Build host OS/AMI/tool versions.
- Vendor package identifiers and checksums.
- Artifact relative paths, sizes and SHA-256 values.
- Build start/end times and result.
- Known limitations or warnings.

The manifest never includes credentials, signing private keys or sensitive environment values.

## 12.9 Integrity and immutability

- SHA-256 is generated locally (or on the build host) before upload; the manifest value is authoritative.
- Uploads of objects at or below `artifacts.multipart_threshold_mb` carry the SHA-256 checksum for server-side validation. Multipart uploads are verified by recomputing the documented composite checksum from per-part checksums, or by download-and-hash; the whole-file SHA-256 is also stored in object metadata.
- Object keys for `manifest.json` and the catalogue entry are written with conditional writes (`If-None-Match: *`) so an existing build ID is never overwritten; a conflict fails with `ARTIFACT_EXISTS`. Bucket versioning is additional protection. When `artifacts.object_lock.enabled` is true, Object Lock retention is applied to published objects.
- A catalogue entry (`indexes/`, conforming to `catalogue-entry.schema.json`) is written last and only after every required object verifies. A partial upload is never visible as a completed build.
- Downloads land in a temporary directory, all checksums are verified, then the directory is atomically promoted.

---

# 13. Device service and Device Manager

## 13.1 Shared device service

One device service used by CLI and API, with typed methods:

- `list_devices()`
- `get_device_info(serial)`
- `get_battery(serial)`
- `get_storage(serial)`
- `list_packages(serial, filter)`
- `install_apk(serial, path, options)`
- `uninstall_package(serial, package)`
- `launch_package(serial, package)`
- `stop_package(serial, package)`
- `capture_screenshot(serial, destination)`
- `stream_logcat(serial, filters)`
- `reboot(serial, mode)`
- `get_device_properties(serial)`

Uses an ADB/Fastboot executable adapter with argument arrays, timeouts and structured errors. No shell interpolation. Serials and package names are validated. APK paths are resolved and checked against `allowed_apk_directories` before installation. Mutating methods acquire the device lock (§10.5).

## 13.2 API

The FastAPI backend listens on `127.0.0.1` by default. The bind address and port are configurable; binding to a non-loopback address requires explicit opt-in and authentication. Remote access is not implemented in release 1.

Routes:

- `GET /api/v1/health`
- `GET /api/v1/devices`
- `GET /api/v1/devices/{serial}`
- `GET /api/v1/devices/{serial}/packages`
- `POST /api/v1/devices/{serial}/packages/install`
- `POST /api/v1/devices/{serial}/packages/uninstall`
- `POST /api/v1/devices/{serial}/packages/{package}/launch`
- `POST /api/v1/devices/{serial}/packages/{package}/stop`
- `POST /api/v1/devices/{serial}/screenshot`
- `GET /api/v1/devices/{serial}/logs` (streaming)
- `POST /api/v1/devices/{serial}/reboot`

Requirements:

- Loopback binding alone is not treated as sufficient protection. The backend validates the `Host` header against an allowlist of the configured loopback host/port (defeating DNS rebinding), validates `Origin` on every state-changing request against `device_manager.allowed_origin`, and requires a per-session random token (issued at `ui start`, held in memory, sent in a header) on all non-health routes.
- Mutating routes validate input, enforce CSRF protection, and return structured operation IDs.
- APK install accepts either a path within `allowed_apk_directories` or an uploaded file stored in a bounded temporary directory; arbitrary server-side paths are rejected with `PATH_NOT_ALLOWED`.
- Destructive actions (uninstall, reboot) require a confirmation token obtained from a first request and presented in a second request.
- No generic arbitrary-command endpoint.
- CORS is bound to the exact configured origin and is not relied on for authentication.
- Log streaming uses WebSocket or Server-Sent Events with bounded buffers (`max_log_buffer_kb`) and closes stale streams.
- Screenshots are stored in a bounded directory with configured retention and served only through an authenticated route that cannot traverse paths.
- Wireless devices follow `allow_wireless_adb` (§7.4).

## 13.3 Frontend

React + TypeScript, intentionally small and developer-focused.

Views:

1. Devices: connected devices, connection state, summary.
2. Applications: installed packages, search/filter, install APK, launch, stop, uninstall.
3. App development: discover configured application build outputs and install them.
4. Logs: logcat streaming, package filter, pause/clear/download.
5. Diagnostics: properties, battery, storage, display, screenshot.
6. Settings: API status, ADB binary path if overridden, log retention, UI preferences.

Requirements:

- Serial and codename are prominent.
- The UI never silently switches target when device connections change; the selected serial is explicit and a disappearing device produces an explicit disconnected state.
- Every destructive operation identifies device and package.
- Show progress, success and actionable error states, including `DEVICE_BUSY`.
- No fabricated or placeholder device data presented as live.
- Explicit disconnected and unauthorised states.
- No child-facing controls or parental-control policy.
- The frontend does not construct ADB commands.

## 13.4 Application workspace

`apps/` is a workspace convention, not a full Android multi-module build system. Each app registers its package name and APK output path in an app manifest (`apps/NAME/app.json`) validated by schema, documented in `apps/README.md`. The CLI can install an explicitly supplied APK without any app build integration.

---

# 14. Security model

- Local Device Manager binds to loopback and is protected by Host/Origin validation and session token (§13.2).
- No public ADB/Fastboot or unauthenticated device API.
- AWS uses IAM roles and standard credential providers; instance metadata requires IMDSv2.
- S3 blocks public access and enforces encryption and TLS.
- Terraform state is private and encrypted.
- No secrets in logs, JSON snapshots, build manifests or Git.
- Every user-supplied filesystem path is validated; traversal outside configured workspace/allowlisted directories is prevented unless explicitly allowed.
- No arbitrary shell execution from configuration.
- Device commands are allowlisted typed operations.
- Destructive device/cloud operations require confirmation per §8.12.
- Bootloader unlock warns that data is erased.
- System and protected packages are protected from uninstall.
- Subprocesses and APIs use timeouts.
- Log and screenshot storage is bounded with configurable retention.
- Tool binaries (Repo, Terraform, platform tools) are verified per §4.2.
- Per-device locking prevents concurrent mutation (§10.5).

---

# 15. Logging and errors

## 15.1 Logging

- Human-readable console output by default; structured JSON log option.
- UTC timestamps.
- Separate operation log files including operation ID and step ID.
- Capture command, working directory, exit code and duration.
- Redact credentials and sensitive values; never log full environments.
- No noisy debug logging by default.

## 15.2 Error model

Stable error codes are defined in `contracts/error-codes.json` and mapped to exit codes per §8.13:

`CONFIG_INVALID`, `CONFIG_INCOMPLETE`, `STATE_VERSION_UNSUPPORTED`, `PATH_NOT_ALLOWED`, `HOST_UNSUPPORTED`, `HOST_DEPENDENCY_MISSING`, `HOST_RESOURCES_INSUFFICIENT`, `SOURCE_SYNC_FAILED`, `SOURCE_DIRTY`, `VENDOR_RESOURCE_MISSING`, `VENDOR_CHECKSUM_MISMATCH`, `DEVICE_PROFILE_INCOMPLETE`, `BUILD_TARGET_UNVERIFIED`, `BUILD_FAILED`, `BUILD_OUTPUT_MISSING`, `BUILD_LOST`, `AWS_AUTH_FAILED`, `AWS_PERMISSION_DENIED`, `TERRAFORM_BACKEND_MISSING`, `TERRAFORM_PLAN_FAILED`, `CLOUD_INSTANCE_NOT_READY`, `CLOUD_QUOTA_INSUFFICIENT`, `CLOUD_BUILD_ACTIVE`, `ARTIFACT_INTEGRITY_FAILED`, `ARTIFACT_EXISTS`, `DEVICE_NOT_FOUND`, `MULTIPLE_DEVICES`, `DEVICE_MISMATCH`, `DEVICE_BUSY`, `BOOTLOADER_LOCKED`, `FLASH_PRECONDITION_FAILED`, `FLASH_FAILED`, `ADB_COMMAND_FAILED`, `CONFIRMATION_REQUIRED`, `CONFIRMATION_DECLINED`, `OPERATION_NOT_FOUND`, `OPERATION_NOT_RESUMABLE`, `INTERNAL_ERROR`.

Every error states what failed, why, whether state changed and the next safe action.

---

# 16. Testing requirements

## 16.1 Unit tests

- JSON configuration loading, layering, precedence, nulls and unknown keys.
- JSON Schema and semantic validation.
- Secret redaction.
- Atomic state writes, process locks and device locks.
- Operation state transitions.
- Dependency invalidation.
- Command argument construction.
- Path validation and traversal prevention.
- Confirmation policy (TTY, `--confirm`, fail-closed).
- Exit-code mapping completeness.
- Artifact manifest generation and checksum verification.
- Conditional-write and multipart checksum logic.
- Device serial selection and package-name validation.
- Terraform argument construction.
- Heartbeat/`interrupted` classification.

## 16.2 Integration tests

Use temporary directories and fake executables to test:

- Host detection, package-manager planning, udev rule planning.
- Tool provenance verification (good and bad checksums).
- Repo command planning and failure handling.
- Build invocation, output discovery and manifest generation.
- Remote build lifecycle against a fake SSM/systemd adapter: start, detach, log offsets, cancel, lost heartbeat.
- AWS CLI and Terraform adapters, including bootstrap.
- S3 upload/download integrity, `If-None-Match` conflicts, partial-upload invisibility.
- ADB device listing, APK install flows, device lock contention between CLI and API.
- API validation, Host/Origin/token enforcement and error responses.
- Frontend integration using mocked backend responses.

No default test requires live AWS or physical hardware.

## 16.3 Contract tests

- CLI `--json` output conforms to `contracts/cli-output/*`.
- API responses conform to the OpenAPI contract.
- Build manifest, catalogue entry, state files and device profile conform to their schemas.
- Terraform outputs match the cloud adapter's expected names/types.
- Every error code has exactly one exit code and is documented.

## 16.4 Quality gates

- Reproducible formatting and linting (`ruff`).
- Python type checking (`mypy`) for public service boundaries.
- Frontend typecheck, Vitest tests and production build.
- Terraform `fmt` and `validate`.
- Unit, integration and contract suites pass.
- ShellCheck for all Bash scripts.
- No secrets or generated workspace files in Git.
- Dependencies pinned via hashed lockfiles.
- `.github/workflows/ci.yml` executes all gates on every change.
- `.github/workflows/release.yml` runs the gates when manually dispatched for a version tag and publishes the runtime bundle.

---

# 17. Installation and developer experience

A clean checkout supports:

```bash
./littleos install
littleos init
littleos config validate
littleos config show --effective
littleos doctor
littleos host prepare
```

Tagged releases publish a runtime bundle and `install.sh` from GitHub Releases. The installer verifies the archive checksum, extracts it into a home directory, creates the virtual environment and installs the CLI; no git clone is required.

Documentation covers: supported host, Python environment creation, CLI installation, frontend development and production build, FastAPI launch, Terraform setup and state bootstrap, AWS profile/SSO setup, workspace and cache locations, running tests, and safe cleanup of generated data.

The CLI is usable without the UI. The UI is optional, installed and run with `littleos ui install` / `littleos ui start`.

---

# 18. Acceptance criteria

Release 1 is accepted only when all applicable criteria pass.

## Foundation

- [ ] A fresh checkout installs the CLI without global Python package mutation.
- [ ] `init` creates valid configuration and workspace.
- [ ] Layered configuration and schema validation work.
- [ ] `plan` is read-only.
- [ ] `doctor` provides actionable results.
- [ ] Operation state is atomic and survives process interruption.
- [ ] Exit codes match the §8.13 mapping.
- [ ] Non-interactive destructive commands fail closed without a matching `--confirm`.

## Host and AOSP

- [ ] Supported Ubuntu host is detected.
- [ ] Host preparation is repeatable and configures USB access rules.
- [ ] Host verification identifies missing tools/resources and unverified tool provenance.
- [ ] Repo source sync records exact revisions.
- [ ] Dirty source changes are never silently discarded.
- [ ] Device build is blocked until the device profile is complete and verified.
- [ ] Build output is checked against profile expectations.
- [ ] A successful build produces a manifest and SHA-256 checksums.

## Remote builds

- [ ] A remote build survives loss of the operator's connection.
- [ ] `build status`, `logs`, `attach` and `cancel` work against a remote build.
- [ ] A build with a stale heartbeat and no active unit is reported `interrupted`, never successful.
- [ ] `cloud down` refuses to stop an instance with an active build.

## AWS

- [ ] Terraform plan is available before apply.
- [ ] `cloud bootstrap` creates a private, encrypted, versioned, locking-capable state backend.
- [ ] AWS resources use least privilege and encryption; IMDSv2 is enforced.
- [ ] Build host is not publicly accessible by default.
- [ ] Private networking provides the egress required to sync, build and use SSM.
- [ ] `cloud up` provisions and verifies compute.
- [ ] Persistent workspace survives `cloud down`.
- [ ] S3 artifacts survive `cloud down`.
- [ ] `cloud destroy` protects storage by default.
- [ ] Idle auto-stop and the optional budget alarm function.
- [ ] Terraform state is remote, private and encrypted.

## Artifacts

- [ ] Publish verifies uploads before the catalogue entry becomes visible.
- [ ] Pull verifies checksums before promotion.
- [ ] Existing build IDs cannot be overwritten, including by concurrent publishers.
- [ ] Multipart uploads are integrity-verified.

## Device operations

- [ ] Multiple connected devices require explicit serial selection.
- [ ] Concurrent mutation of one device by CLI and UI is prevented (`DEVICE_BUSY`).
- [ ] Device identity is checked before flash.
- [ ] Flash plan shows exact image/partition actions.
- [ ] Unlock and flash require interactive typed confirmation.
- [ ] ADB operations have timeouts and structured errors.
- [ ] No arbitrary shell endpoint is exposed.
- [ ] Wireless ADB behaves per `allow_wireless_adb`.

## Device Manager

- [ ] UI shows actual connected-device state.
- [ ] App install/update/launch/stop/uninstall work against a test device or fake ADB adapter.
- [ ] Logs stream and can be stopped.
- [ ] Screenshots are captured and served safely.
- [ ] UI cannot target an unintended device silently.
- [ ] Backend binds to loopback by default and rejects requests with invalid Host, Origin or session token.
- [ ] APK install rejects paths outside allowlisted directories.

## Quality

- [ ] All automated tests and CI gates pass.
- [ ] Documentation matches implemented commands.
- [ ] No secrets, source checkout, build output or Terraform state are committed.
- [ ] No unimplemented feature is presented as working.
- [ ] Device profile is complete, with evidence and any go/no-go status recorded in its `notes`.

---

# 19. Delivery plan and agent work breakdown

Agents work in parallel only across the boundaries below. One integration owner controls shared interfaces, schemas and final merge.

## Agent 0 — Architecture/integration owner

Owns: this specification, repository conventions, everything under `contracts/`, error codes and exit-code mapping, the operation model, service interfaces, integration, review and acceptance.

Publishes all contracts in §5.3 — including the device profile schema, build manifest schema and catalogue entry schema — before dependent implementation begins. Resolves conflicts by changing the shared contract, not by adding adapters.

## Agent 1 — CLI foundation and configuration

Delivers: Python package and executable; config loader/layering/schema validation; context, errors, logging, subprocess executor; atomic state, locks, operation model, confirmation policy; `init`, `config`, `doctor`, `plan`, `status`, `operations`; hashed lockfiles; unit tests and CLI docs.

## Agent 2 — Host, source and build

Delivers: host inspection/preparation/verification including USB rules and tool provenance; Bash scripts with ShellCheck coverage; Repo installation and source sync/lock/status; vendor acquisition/verification framework; build workflow with verified-target gate, manifest and checksum generation; remote build runner and detached execution protocol (§9) in coordination with Agent 3; fake-command integration tests.

Must not invent device-specific target or resource details.

## Agent 3 — AWS and Terraform

Delivers: Terraform bootstrap, modules and environment; state backend documentation; EC2, EBS, S3, IAM, SSM, networking (NAT, endpoints), budget and idle-shutdown; cloud CLI adapter and commands; instance-side scripts for SSM execution; cloud lifecycle tests with mocked Terraform/AWS; cost and destructive-operation safeguards.

## Agent 4 — Artifact subsystem

Delivers: manifest and catalogue implementation against Agent 0's schemas; build ID generation; SHA-256 generation/verification; S3 publish/list/inspect/pull/delete/prune with conditional writes and multipart verification; local filesystem and S3 adapters; integrity and failure-recovery tests.

## Agent 5 — Device service and CLI

Delivers: ADB/Fastboot adapter; discovery and inspection; package management; screenshot/logcat/reboot; device locks; wireless policy; device profile validation; unlock/flash safety gates and profile-driven executor consuming Agent 4's manifest; fake ADB tests.

Does not implement a guessed device flashing recipe.

## Agent 6 — Device Manager UI

Delivers: FastAPI backend using the shared device service; typed request/response models and OpenAPI; Host/Origin/token controls; upload and allowlist handling; React + TypeScript frontend; device, applications, logs and diagnostics views; `ui` commands; API/frontend tests.

Does not duplicate ADB command construction in the frontend or API layer.

## Integration sequence

1. Agent 0 publishes shared contracts and the neutral device template.
2. Agent 1 delivers the foundation (configuration, state, locks, executor).
3. Agents 2, 3 and 4 implement against the contracts and foundation.
4. Agent 5 implements the device service after Agent 4's manifest is available for flash verification.
5. Agent 6 consumes Agent 5's service and API contract.
6. The integration owner runs all quality gates and fixes integration defects.
7. End-to-end validation runs on a supported Ubuntu host and AWS account.
8. Physical build/flash acceptance waits for a complete, verified device profile.

---

# 20. Agent execution rules

Every agent MUST:

1. Read this specification and the existing repository before editing.
2. Inspect actual files and current implementation; do not assume the proposed tree exists.
3. Implement the smallest complete slice within its ownership.
4. Preserve shared contracts; propose contract changes to Agent 0 before implementing incompatible alternatives.
5. Never invent APIs, cloud resource attributes, AOSP targets, vendor sources or device commands.
6. Add tests for behaviour and failure paths.
7. Run relevant tests, linters and formatters.
8. Update documentation and examples to match behaviour.
9. Avoid unrelated refactors, abstractions, comments and compatibility shims.
10. Avoid placeholder implementations that report success.
11. Preserve enough error context for diagnosis without exposing secrets.
12. Report files changed, decisions made, commands/tests run, results, known blockers and exact external facts required.

## Definition of done

A task is complete only when:

- The behaviour is implemented end to end within its scope.
- Inputs and outputs are validated.
- Failure paths are handled.
- State changes are safe and observable.
- Automated tests cover normal and failure cases.
- Documentation and configuration examples are accurate.
- No test is skipped merely to make the task pass.
- No placeholder or fake success path remains.

---

# 21. Implementation order

Shared contracts and safety gates are established before parallel work.

**Sprint 1 — Foundation and contracts**

1. Repository skeleton, CI workflow, lockfile tooling.
2. All `contracts/` schemas (project, device profile, manifest, catalogue, state, CLI output, error codes, OpenAPI skeleton).
3. Neutral device profile template and project defaults.
4. CLI executable and install.
5. Config layering and validation.
6. State, locks and operation model.
7. Confirmation policy and exit codes.
8. `doctor`, `plan`, `status`, `operations`.
9. Tests and docs.

**Sprint 2 — Host and source**

1. Host inspection, preparation (including USB rules) and verification.
2. Tool provenance verification.
3. Repo installation.
4. AOSP source sync and lock.
5. Vendor resource framework.
6. Host/source integration tests.

**Sprint 3 — Cloud, artifacts and remote builds**

1. Terraform bootstrap, backend and modules.
2. EC2/SSM/EBS lifecycle, networking, idle shutdown and budget.
3. S3 artifact bucket and IAM.
4. Cloud CLI commands.
5. Build orchestration: local build, manifest and checksum generation.
6. Remote runner, detached execution, log offsets, cancel and heartbeat.
7. Artifact storage adapters; publish/pull/verify integration.

**Sprint 4 — Device**

1. Device profile completeness gate.
2. ADB service, device locks and device CLI.
3. Application commands.
4. Flash safety framework.
5. Physical device profile verification and first physical build (gated on a complete verified profile).

**Sprint 5 — Device Manager**

1. FastAPI integration with security controls.
2. React UI.
3. App lifecycle operations.
4. Logs and diagnostics.
5. End-to-end Device Manager tests.

Sprints may be reordered for independent work. Shared contracts and safety gates are not skipped.

---

# 22. Fixed architectural decisions

| Area | Decision |
|---|---|
| CLI | Python 3.12+, `argparse` |
| Host automation | Bash |
| Configuration | JSON + JSON Schema Draft 2020-12 (`jsonschema`) |
| State | Versioned JSON files, atomic writes, advisory file locks |
| AOSP | Google's Repo and native build system |
| Host baseline | Ubuntu 24.04 x86_64 |
| Cloud | AWS |
| Infrastructure as code | Terraform ≥ 1.10, tested range pinned |
| Terraform state | S3 backend, native lockfile locking, bootstrapped by `cloud bootstrap` |
| Compute | EC2, configurable instance type |
| Remote build execution | Detached systemd unit via SSM, state on persistent volume |
| Persistent workspace | Separate EBS volume |
| Durable artifacts | S3, conditional writes, versioning, SHA-256 manifest |
| Remote access | AWS SSM, no public SSH |
| Private network egress | NAT gateway (or existing egress) plus S3 gateway endpoint |
| Device protocol | ADB/Fastboot |
| Device API | FastAPI, loopback, Host/Origin/session-token validation |
| Device UI | React + TypeScript (Vite, Vitest) |
| Concurrency control | Advisory file locks per workspace, cloud stack and device |
| Dependencies | Hashed lockfiles; additions require an explicit recorded decision |
| Tests | pytest, Vitest, Terraform validation, ShellCheck, contract tests |
| CI | GitHub Actions running all quality gates |
| Database | None |
| Containers | None required |
| Release signing | Out of scope; production builds record `release_signed: false` |
| Device target | Profile-driven; target and build recipe established by the device profile |
| Destructive actions | Explicit plan and confirmation; interactive-only for device operations |

**The first end-to-end milestone is not a successful AOSP compilation.** It is: install the CLI on a clean Ubuntu host, validate configuration, bootstrap state and provision an AWS build host, preserve source/cache storage, run a detached traceable build, publish a checksummed artifact bundle to S3, pull and verify that bundle locally, detect a tablet over USB, and install a development APK through both CLI and Device Manager. Physical OS flashing is the final device-specific milestone and remains gated on verified hardware documentation.