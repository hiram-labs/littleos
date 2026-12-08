# LittleOS

LittleOS is a configuration-driven platform for developing, building, packaging,
deploying and managing a custom AOSP-based Android operating system for tablets.

This repository contains the commands, workflows, AWS infrastructure, artifact
pipeline, device service and local Device Manager. Start with
[docs/device-playbook.md](docs/device-playbook.md).

## Supported host

- Ubuntu 24.04 LTS x86_64 (release 1)
- Python 3.12+ (the repository also runs on 3.11 for development; `doctor`
  enforces the configured minimum)
- Bash 5+, Git, Google's Repo, Terraform 1.10+, AWS CLI v2, ADB/Fastboot
- Node.js 22+ and npm only for Device Manager frontend development

## Install from a release

Download `install.sh` and the matching `littleos-X.Y.Z.tar.gz` from GitHub
Releases, then:

```bash
bash install.sh --home "$HOME/.littleos"
export PATH="$HOME/.littleos/bin:$PATH"
littleos init
```

The installer verifies the archive checksum, extracts the runtime bundle into
the home directory, creates its virtual environment and installs the CLI. It
needs Python 3.12+; no git clone, Node.js or npm.

`littleos init` then creates `config/project.json` and
`config/devices/device.json`. Generic use needs no edits; fill `project.json`
for cloud/AWS settings and `device.json` for build/flash.

## Development setup

For the full zero-to-working walkthrough (host, device, Device Manager, AWS,
build, artifacts and flash), see [docs/device-playbook.md](docs/device-playbook.md).

```bash
./littleos install
./littleos init
./littleos config validate
./littleos config show --effective
./littleos doctor
./littleos host prepare
```

`./littleos` prefers `.venv/bin/littleos` created by `littleos install`, otherwise
it runs the checked-out package directly.

## Releasing

```bash
git push origin main
git tag -a v0.1.0 -m "LittleOS 0.1.0"
git push origin v0.1.0
gh workflow run release.yml --ref v0.1.0
```

The workflow requires a `vX.Y.Z` tag, derives the version from it, gates,
builds and smoke-tests the bundle, then publishes it with `install.sh` and
`SHA256SUMS`. Add `-f publish=false` for a build-only run. Move and force-push
the tag only to rebuild an unpublished version.

## Configuration

Configuration is layered in this order (later overrides earlier):

1. `config/default.json`
2. `config/project.json` (or `--config PATH`)
3. selected build profile in `config/profiles/NAME.json`
4. environment variables prefixed with `LITTLEOS_` (nested keys use `__`,
   for example `LITTLEOS_CLOUD__REGION=eu-west-2`)
5. explicit CLI flags

Device facts are read from `config/devices/<device.profile>.json`. `littleos
init` seeds it from `config/devices/device.example.json`; the template leaves
identity and all device facts unset. Build and flash fail closed with
`DEVICE_PROFILE_INCOMPLETE` until authoritative values are supplied.

Cloud defaults resolve the instance type, Ubuntu AMI, availability zone and
S3 bucket names; set `cloud.enabled` and `cloud.region` to use them.

## Commands

See `docs/cli.md` for the complete command reference and `littleos plan COMMAND`
for read-only action plans.

## Layout

- `cli/littleos` — Python package and workflow engine
- `contracts/` — authoritative JSON Schemas, error codes and OpenAPI
- `infrastructure/aws` — Terraform bootstrap, modules and environments
- `scripts/` — narrow Bash tasks for host, Android, cloud and device operations
- `device-manager` — FastAPI backend and React/TypeScript frontend
- `tests/` — unit, integration and contract tests
- `workspace/` — generated runtime data (gitignored)

## Tests and quality gates

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements/dev-lock.txt
.venv/bin/pytest
.venv/bin/ruff check cli device-manager/backend
.venv/bin/mypy
```

Frontend:

```bash
cd device-manager/frontend
npm ci
npm run typecheck
npm test
npm run build
```
