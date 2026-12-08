# Bootstrap runbook

For the complete zero-to-working sequence, see
[`docs/device-playbook.md`](../device-playbook.md).

## 1. Host

```bash
./littleos install
./littleos init
./littleos config validate
./littleos doctor
./littleos host prepare
```

A re-login may be required before USB group access is effective.

## 2. AWS credentials

Use the standard AWS credential chain (profile or SSO). No AWS secrets are
stored in project configuration.

```bash
aws sso login --profile "$AWS_PROFILE"
export AWS_PROFILE
```

## 3. Terraform state bucket

Set `cloud.terraform_backend.bucket` (and optionally `key`, `region`,
`kms_key_id`), then:

```bash
littleos cloud bootstrap
```

Bootstrap uses a local throwaway Terraform configuration under
`workspace/terraform/bootstrap/`. The bucket has versioning, encryption,
Block Public Access, a TLS-only bucket policy and S3-native lockfile locking.
Its own state stays in `workspace/terraform/bootstrap/` (gitignored).

## 4. Provision compute

```bash
littleos cloud validate
littleos cloud plan
littleos cloud up --confirm "cloud up development eu-west-2"
littleos cloud prepare
littleos cloud status
```

`cloud up` waits for EC2 `running` and SSM `Online`, verifies Terraform outputs
against `contracts/terraform-outputs.schema.json`, and records identifiers in
`workspace/state/cloud.json`.

## 5. Persistent storage

The workspace EBS volume and the S3 artifact bucket are separate from compute.
`cloud down` stops or terminates compute according to `cloud.down_mode` and
never runs `terraform destroy`. `cloud destroy` preserves storage unless
`--include-storage` is supplied; deleting a non-empty artifact bucket also
requires `--purge`.
