# LittleOS device playbook

Without a device profile, the CLI, host, Device Manager, apps, source, cloud and
artifacts still work. `build` and `device flash` stay gated on a complete,
evidence-backed profile and fail closed with `DEVICE_PROFILE_INCOMPLETE` (see
§2).

The workflow is manufacturer-agnostic; only the evidence sources change (see
§4). Before flashing you need a complete profile, a matching build with verified
checksums, and the expected codename with an unlocked bootloader.

---

## 1. Mental model

### 1.1 Boot chain

| Stage | What runs | Needs | Supplied by |
|---|---|---|---|
| 1 | **Boot ROM** in the SoC | key fused into silicon | silicon |
| 2 | **Primary bootloader** (PBL → XBL) | signed next stage, DRAM/storage init | OEM firmware |
| 3 | **Android bootloader** (ABL): Fastboot, AVB, slot choice, loads kernel | signed `vbmeta` + boot image | OEM firmware; unlock lives here |
| 4 | **Kernel** and first-stage init ramdisk (`boot.img`, possibly `init_boot`) | DTB + cmdline | your build |
| 5 | **First-stage init**: dm-verity, mounts `super` | ramdisk + fstab | your build |
| 6 | **Second-stage init**: SELinux, properties, daemons | `system`/`vendor` | your build |
| 7 | **Zygote** | system/framework | your build |
| 8 | **`system_server`** | system/framework | your build |
| 9 | **UI / launcher** | system apps | your build |

A custom build replaces stages 4–9. Stages 1–3 stay factory unless a vendor
package updates firmware.

### 1.2 Modes

| Mode | What it is | Use |
|---|---|---|
| Normal boot | stages 1 → 9 | everyday operation |
| **Bootloader mode** | stops at stage 3, speaks **Fastboot** over USB | flashing, erasing, unlocking |
| Fastbootd | userspace Fastboot from Android/recovery | logical partitions in `super` |
| Recovery | minimal environment | OTA/sideload, factory reset |
| Android + **ADB** | normal OS with `adbd` | detect, inspect, install APKs, shell |

- ADB needs a running Android or recovery; on a blank device use the hardware
  key combo (usually Power + Volume Down).
- All writes go through Fastboot in bootloader mode. `adb reboot bootloader` and
  `adb reboot fastboot` are convenience only.

### 1.3 Factory images

A factory image bundles the bootloader, radio/modem firmware, OS images,
`flash-all` and checksums. Use it to reach the required firmware baseline,
restore a failed build, and check partition names.

No restore path, no flash.

### 1.4 What LittleOS does

```text
complete profile + source lock + verified vendor packages
        |
        v
littleos build  ->  out/target/product/<product>/*.img
        |
        v
bundle: images/ + metadata/ + logs/ + manifest.json + checksums.sha256
        |
        +--> artifacts publish/pull (optional, S3)
        v
littleos device flash
   1. profile complete? build completed? checksums? codename matches manifest?
   2. device reports profile codename? bootloader unlocked?
   3. interactive typed confirmation
   4. ordered Fastboot flash/erase/reboot steps from the profile, stop on first failure
        |
        v
littleos device verify  (boot, fingerprint, version, identity, checks)
```

Gates before any write:

- complete profile (`DEVICE_PROFILE_INCOMPLETE`) and lunch target
  (`BUILD_TARGET_UNVERIFIED`);
- completed build with local bundle, valid checksums and matching codename;
- device product equals profile codename (`DEVICE_MISMATCH`);
- bootloader reports unlocked (`BOOTLOADER_LOCKED`);
- interactive typed confirmation, no TTY means `CONFIRMATION_REQUIRED`;
- one operation per device (`DEVICE_BUSY`);
- stop at the first failed step (`FLASH_FAILED`).

Refuses to:

- invent a lunch target, partition, image name, URL, unlock command or flash order;
- flash arbitrary zips/images or do TWRP-style installs;
- `adb sideload` or install recovery zips;
- do slot arithmetic — profile steps name exact partitions (for example `boot_a`);
- continue after a failure or improvise fallback commands;
- run unattended (`device flash` and `device unlock` reject `--confirm`).

Notes:

- `flash.strategy` is validated, but `flash.steps` execute.
- `plan device flash` lists gates, not resolved commands; review `flash.steps` in
  the profile for exact writes.

---

## 2. Device profile

| Part | Meaning | Usual source |
|---|---|---|
| identity | codename the bootloader reports; must match exactly | device (`fastboot getvar product`) |
| build recipe | `lunch` target and product | device tree `AndroidProducts.mk` / build docs |
| sources | device tree + kernel repos, pinned commits, paths | AOSP/community repos; OEM GPL source |
| vendor blobs | driver packages, version + SHA-256 | OEM package or extracted from stock firmware |
| firmware baseline | required bootloader/modem version + verification | OEM firmware/factory-image notes |
| partitions | slot layout, dynamic partitions, mappings | device (`getvar all`, block names), stock images |
| images | build outputs and target partitions | build output + device tree board config |
| flash plan | ordered flash/erase/reboot/command steps | OEM docs or verified community procedure |
| unlock | whether/how to unlock, prerequisites, wipe warning | OEM unlock docs |
| verification | fingerprint/version/checks that prove success | AOSP conventions + your build |
| factory restore | how to return to stock | OEM factory images / restore tooling |

The AOSP release/tag/manifest revision and build variant are project config
(`android.*`), not device profile fields. The selected build profile replaces
the `-user`, `-userdebug` or `-eng` suffix of `build.lunch_target`; the target
must include one.

Build requires identity, build recipe and sources. A declared image list is
optional: when empty, the build discovers `*.img` in the product output; when
present, it verifies those names. Flash requires identity, firmware, flash plan,
unlock (when enabled), verification and factory restore. The partition table
documents the layout; `flash.steps` is the executable sequence. Sections not
needed for the current workflow may be omitted; the gate reports missing paths.

Evidence rules:

- Record value, source, version/date and verification method.
- Trust order: device > OEM docs > AOSP > community. Confirm community facts on
  hardware.
- Schema validation checks shape, not truth. Leave unknowns `null`; never copy
  another device's values.
- Record evidence sources and any go/no-go status in the profile `notes`.
- Profile changes invalidate vendor verification, builds and flash eligibility.

---

## 3. Zero to working

Run from the repository root, in order.

### Phase 0 — Prerequisites

- Ubuntu 24.04 LTS x86_64 (release 1 target)
- Python 3.12+, Bash 5+, Git
- Google Repo, Terraform 1.10+, AWS CLI v2, ADB/Fastboot
- Node.js 22+ and npm only for the Device Manager frontend
- An Android tablet with USB debugging enabled (device/app workflows)

Repo and the AOSP toolchain are needed only on the build host; `cloud prepare`
installs them on the instance. Terraform/AWS CLI and ADB/Fastboot are needed on
the operator host for cloud and device operations.

```bash
python3 --version
git --version
repo --version
terraform version
aws --version
adb version
fastboot --version
node --version
```

### Phase 1 — Install the CLI

Release installs use the installer's `bin/littleos` (default
`~/.littleos/bin/littleos`); it has already created the home and installed the
CLI. From a checkout:

```bash
./littleos install
./littleos --version
```

Creates `.venv`, installs the hashed lockfile with `--require-hashes`, and
installs the checkout in editable mode. Rerunning is safe.

### Phase 2 — Initialise the project

```bash
./littleos init
./littleos config validate
./littleos config show --effective
```

`init` creates `config/project.json`, seeds
`config/devices/<device.profile>.json` (default `config/devices/device.json`)
and creates `workspace/`. It does not overwrite files unless `--force`, which
backs them up.

### Phase 3 — Feasibility triage and profile

Answer from evidence before touching hardware:

| Question | Pass | If it fails |
|---|---|---|
| Can the bootloader be unlocked? | official procedure or proven exploit; not carrier-locked | stop; device-only research |
| Device tree + kernel source pinned to commits? | yes | you are writing a port |
| Vendor blobs obtainable? | OEM package or extractable from stock firmware | port incomplete |
| Firmware baseline + stock images available? | yes | no compatible build or restore |
| Restore-to-stock path documented? | yes | do not flash |
| Fastboot reports a stable `product`? | yes | LittleOS cannot verify identity |

Outcome: feasible, research-only, or no-go. Record it in the profile `notes`.

`init` seeds `config/devices/device.json`. Edit it in place, or for a named
profile copy the template and point `device.profile` at it:

```bash
cp config/devices/device.example.json config/devices/<name>.json
# set device.profile to <name> in config/project.json
# fill config/devices/<name>.json from evidence
./littleos config validate
```

Fill the build or flash parts from §2 as needed, and record sources in `notes`.
`config validate` checks shape only.

### Phase 4 — Prepare the host (local builds)

Skip the AOSP toolchain for an AWS build; `cloud prepare` installs it on the
instance instead. The operator host still needs `adb`, `fastboot` and USB udev
rules for device detection and flashing.

```bash
./littleos doctor
./littleos host prepare
./littleos host verify
```

`host prepare` installs apt packages, USB udev rules and group membership, then
verifies postconditions. It uses `sudo` internally; do not run the CLI under
`sudo`. Re-login may be needed for USB access.

`doctor` exits `12` on failure. A missing optional device is `SKIP`. Tool
provenance shows `WARN` until checksums are pinned in `host.tools.<name>.sha256`.

### Phase 5 — Source checkout (local builds)

Skip for an AWS build; Phase 6 `cloud sync` creates the remote checkout and
lock.

Set an explicit revision in `config/project.json`:

```json
{
  "android": {
    "manifest_revision": "refs/tags/android-14.0.0_r1"
  }
}
```

```bash
./littleos source sync
./littleos vendor acquire
./littleos vendor verify
./littleos source lock
./littleos source status
./littleos source verify
```

`sync` refuses to discard local changes unless `--discard-local-changes` is
passed. The lock records the manifest commit and every project revision.

### Phase 6 — AWS build host (optional)

Use the standard AWS credential chain; no secrets in JSON.

```bash
aws sso login --profile "$AWS_PROFILE"
export AWS_PROFILE
```

Minimum cloud configuration:

```json
{
  "cloud": {
    "enabled": true,
    "region": "eu-west-2"
  }
}
```

Defaults, all overridable:

| Key | Effective default | Source |
|---|---|---|
| `enabled` | `false` | static; set `true` to provision |
| `region` | `eu-west-2` | static |
| `environment` | `development` | static; used in bucket and state names |
| `instance_type` | `m6i.8xlarge` | static |
| `ami_owner` / `ami_name_filter` | Canonical `099720109477` / Ubuntu Noble | static; `ami_id` overrides |
| `network.mode` | `create` | static; `existing` requires `subnet_id` |
| `availability_zone` | `<region>a` | derived when `network.mode: create` |
| `artifact_bucket` | `littleos-artifacts-<account>-<region>-<environment>` | derived from STS account |
| `terraform_backend.bucket` | `littleos-tfstate-<account>-<region>` | derived from STS account |
| `terraform_backend.key` | `<project>/<environment>/terraform.tfstate` | derived |
| `terraform_backend.region` | `cloud.region` | derived |

`cloud validate` prints the resolved values. Override any row; set explicit
bucket names only if the account-derived names conflict with naming policy.

```bash
./littleos cloud bootstrap
./littleos cloud validate
./littleos cloud plan
./littleos cloud up --confirm "cloud up development eu-west-2"
./littleos cloud prepare
./littleos cloud sync
./littleos cloud status
```

`cloud up` waits for EC2 `running` and SSM `Online`, verifies Terraform outputs
and records identifiers in `workspace/state/cloud.json`. `cloud prepare` installs
the AOSP build packages, Repo, AWS CLI, pinned runner and Python environment,
creates the `littleos` build user, writes `/etc/littleos/config-snapshot.json`,
mounts the persistent workspace and installs idle shutdown.

`cloud sync` runs `source sync`, `vendor acquire`, `vendor verify` and
`source lock` on the instance, then copies the lock into local state. No local
AOSP checkout or vendor download is required for remote builds. Re-run it after
changing the manifest revision. Re-run `cloud prepare` after changing the device
profile or project configuration; it snapshots both onto the instance.

### Phase 7 — Build

```bash
./littleos build --local --jobs 32
./littleos build --local --profile production --jobs 32
./littleos build status
./littleos build logs BUILD_ID --follow
```

Remote builds use the instance prepared and synced in Phase 6; the local host
and source phases are not used.

```bash
./littleos build --remote --jobs 32
./littleos build status
./littleos build attach BUILD_ID
./littleos build cancel BUILD_ID
```

A successful build writes `workspace/artifacts/BUILD_ID/` with images, logs,
metadata, `manifest.json` and `checksums.sha256`.

### Phase 8 — Artifacts

```bash
./littleos artifacts publish BUILD_ID
./littleos artifacts list
./littleos artifacts pull BUILD_ID
./littleos artifacts verify BUILD_ID
```

Publishing writes the catalogue entry only after every object verifies. Build IDs
are immutable.

### Phase 9 — Prepare the device (stock first)

1. Boot stock Android to the home screen; connect Wi-Fi.
2. Enable Developer options (tap **Build number** 7 times), then **OEM
   unlocking**. Greyed out means the device is not unlockable; stop.
3. Enable USB debugging (optional while Android still boots).
4. Update stock firmware to the profile's baseline (OTA or factory image).
5. Back up; unlocking wipes all user data.
6. Enter bootloader mode (hardware keys, or `adb reboot bootloader` while Android
   runs); confirm with `fastboot devices`.
7. Unlock via the profile's verified procedure (commonly `fastboot flashing
   unlock`; some vendors differ). Confirm on screen; the wipe happens now.
8. Verify:
   - `fastboot getvar product` equals the profile `codename`;
   - `fastboot getvar unlocked` reports yes.

A product mismatch means the evidence is wrong; fix it rather than forcing the
profile. Missing Fastboot variables fail closed.

`device detect` and `device inspect` are read-only. `device unlock` is gated by
`unlock.enabled` plus `deployment.allow_bootloader_unlock` and is interactive
only. Manual OEM unlocking outside LittleOS is fine.

### Phase 10 — Flash and verify

```bash
./littleos device detect
./littleos device inspect --serial SERIAL
# review flash.steps in config/devices/<codename>.json
./littleos plan device flash BUILD_ID --serial SERIAL
./littleos device flash BUILD_ID --serial SERIAL
./littleos device verify --serial SERIAL
```

- Read the profile steps before confirming; the phrase includes build ID and
  serial.
- First boot takes minutes; do not power off.
- `device verify` needs Android running (ADB).
- Bootloop or no boot: Phase 11. Do not retry blindly.

### Phase 11 — Restore drill

- Run the stock restore once and confirm the device boots. Record the exact
  procedure in `factory_restore.procedure`.
- Re-lock only when fully stock; locking over custom images can brick.
- Log build ID, serial, profile revision/hash, firmware version and sources used.

### Phase 12 — Device Manager and apps (optional)

Not required for build or flash. Use `device detect` / `device inspect` and
Fastboot/ADB for feasibility evidence.

```bash
./littleos ui install
./littleos ui start
./littleos device detect
./littleos app install /absolute/path/app.apk --allow-path
```

Open <http://127.0.0.1:8765/> and paste the token from
`workspace/state/ui.json` into **Settings → session token**. With multiple
devices pass `--serial`. Without `--allow-path`, APKs must live under
`device_manager.allowed_apk_directories` (default `workspace/apps`,
`workspace/artifacts`). Stop with `./littleos ui stop`.

### Phase 13 — Clean up

```bash
./littleos cloud down                 # stop compute; keep EBS + S3
./littleos cloud destroy              # remove compute; keep storage
./littleos build clean --out --confirm "build clean out"
./littleos host cleanup --cache --ccache
```

`cloud destroy --include-storage` removes storage; deleting a non-empty artifact
bucket also needs `--purge`.

---

## 4. Device classes

| Class | Published | Profile impact |
|---|---|---|
| Google Pixel | factory images, driver binaries, unlock docs, AOSP tree + kernel | assembly + verification |
| Mainstream OEM | GPL kernel, stock firmware; community trees/recipes; gated unlock | more evidence work; expect a conditional ADR |
| Community-only or locked (Amazon Fire, carrier-locked) | OTA and kernel source at most; no official unlock/blobs/images | research target; likely no-go until hardware-verified |

---

## 5. Failure modes

| Symptom or code | Meaning | Action |
|---|---|---|
| `DEVICE_PROFILE_INCOMPLETE` | profile missing facts | fill from evidence; never guess a lunch target |
| `BUILD_TARGET_UNVERIFIED` | no verified lunch target | set `build.lunch_target` from device docs |
| `SOURCE_SYNC_FAILED` | no source lock or bad revision | `source sync` / `source lock` |
| `VENDOR_RESOURCE_MISSING`, `VENDOR_CHECKSUM_MISMATCH` | missing or wrong blobs | re-acquire the exact version |
| `BUILD_OUTPUT_MISSING` | required image not produced | fix profile/build |
| `ARTIFACT_INTEGRITY_FAILED` | bundle missing or corrupt | rebuild or pull again |
| `ARTIFACT_EXISTS` | build IDs are immutable | new build, or `pull --force` locally |
| `DEVICE_MISMATCH` | wrong device/codename | stop; fix evidence |
| `BOOTLOADER_LOCKED` | locked or not reported | unlock officially; unreported = cannot proceed |
| `FLASH_PRECONDITION_FAILED` | build/artifact/verification gate failed | read the message |
| `FLASH_FAILED` | a Fastboot step failed | stop; restore; investigate |
| `CONFIRMATION_REQUIRED` | no TTY or missing phrase | run interactively |
| `DEVICE_BUSY` | lock held | `littleos locks list`; clear only stale locks |
| `MULTIPLE_DEVICES` | more than one device | pass `--serial` |
| `HOST_DEPENDENCY_MISSING` | tool missing | install or set `host.tools.<name>.path`; rerun `doctor` |
| `TERRAFORM_BACKEND_MISSING` | state backend not configured | set and bootstrap `cloud.terraform_backend` |
| `CLOUD_QUOTA_INSUFFICIENT` | insufficient AWS capacity | request quota or smaller instance |
| `STATE_VERSION_UNSUPPORTED` | incompatible state version | use a compatible LittleOS version |

Diagnostics:

```bash
./littleos doctor
./littleos plan COMMAND
./littleos operations list
./littleos operations show OPERATION_ID
./littleos locks list
```

---

## 6. References

- `contracts/device-profile.schema.json` — profile shape.
- `config/devices/device.example.json` — neutral profile template.
- `docs/cli.md` — command reference.
