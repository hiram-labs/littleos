locals {
  name = "${var.project_name}-${var.environment}"
  tags = {
    Project     = var.project_name
    Environment = var.environment
    UseSSM      = tostring(var.use_ssm)
  }
}

module "network" {
  source = "../../modules/network"

  name                = local.name
  mode                = var.network_mode
  egress              = var.network_egress
  s3_gateway_endpoint = var.s3_gateway_endpoint
  vpc_cidr            = var.vpc_cidr
  subnet_cidr         = var.subnet_cidr
  availability_zone   = var.availability_zone
  existing_subnet_id  = var.subnet_id
  tags                = local.tags
}

module "artifact_bucket" {
  source = "../../modules/artifact-bucket"

  bucket              = var.artifact_bucket
  sse_type            = var.sse_type
  kms_key_id          = var.kms_key_id
  retention_days      = var.artifact_retention_days
  force_destroy       = var.purge_artifacts
  object_lock_enabled = var.object_lock_enabled
  object_lock_mode    = var.object_lock_mode
  object_lock_days    = var.object_lock_days
  tags                = local.tags
}

module "iam" {
  source = "../../modules/iam"

  name                = coalesce(var.instance_role_name, local.name)
  artifact_bucket_arn = module.artifact_bucket.bucket_arn
  tags                = local.tags
}

module "build_storage" {
  source = "../../modules/build-storage"

  name              = local.name
  availability_zone = module.network.availability_zone
  size_gb           = var.workspace_volume_size_gb
  volume_type       = var.workspace_volume_type
  iops              = var.workspace_volume_iops
  throughput        = var.workspace_volume_throughput
  tags              = local.tags
}

module "build_instance" {
  source = "../../modules/build-instance"

  name                  = local.name
  instance_type         = var.instance_type
  ami_id                = var.ami_id
  ami_owner             = var.ami_owner
  ami_name_filter       = var.ami_name_filter
  subnet_id             = module.network.subnet_id
  vpc_id                = module.network.vpc_id
  availability_zone     = module.network.availability_zone
  root_volume_gb        = var.root_volume_gb
  workspace_volume_id   = module.build_storage.volume_id
  instance_profile_name = module.iam.instance_profile_name
  spot                  = var.spot
  public_ip             = var.public_ip
  tags                  = local.tags
}

module "budget" {
  source = "../../modules/budget"

  name               = local.name
  budget_usd         = var.budget_monthly_usd
  notification_email = var.budget_notification_email
  tags               = local.tags
}
