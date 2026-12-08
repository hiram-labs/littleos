from __future__ import annotations

from littleos.cloud.naming import (
    artifact_bucket_name,
    default_availability_zone,
    state_bucket_name,
    state_key,
)


def test_bucket_names_are_deterministic_and_valid() -> None:
    assert artifact_bucket_name("us-east-1", "development", "123456789012") == (
        "littleos-artifacts-123456789012-us-east-1-development"
    )
    assert state_bucket_name("us-east-1", "123456789012") == (
        "littleos-tfstate-123456789012-us-east-1"
    )
    assert state_key("littleos", "development") == (
        "littleos/development/terraform.tfstate"
    )
    assert default_availability_zone("us-east-1") == "us-east-1a"


def test_bucket_names_sanitize_components() -> None:
    name = artifact_bucket_name("EU West 2", "Dev_Env", "123456789012")
    assert name == "littleos-artifacts-123456789012-eu-west-2-dev-env"
    assert len(name) <= 63
