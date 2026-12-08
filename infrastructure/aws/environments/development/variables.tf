variable "project_name" { type = string }
variable "environment" { type = string }
variable "region" { type = string }
variable "instance_type" { type = string }
variable "ami_id" {
  type    = string
  default = null
}
variable "ami_owner" {
  type    = string
  default = null
}
variable "ami_name_filter" {
  type    = string
  default = null
}
variable "budget_notification_email" {
  type    = string
  default = null
}
variable "root_volume_gb" { type = number }
variable "workspace_volume_size_gb" { type = number }
variable "workspace_volume_type" { type = string }
variable "workspace_volume_iops" {
  type    = number
  default = null
}
variable "workspace_volume_throughput" {
  type    = number
  default = null
}
variable "availability_zone" { type = string }
variable "subnet_id" {
  type    = string
  default = null
}
variable "network_mode" { type = string }
variable "network_egress" { type = string }
variable "s3_gateway_endpoint" { type = bool }
variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}
variable "subnet_cidr" {
  type    = string
  default = "10.42.10.0/24"
}
variable "artifact_bucket" { type = string }
variable "instance_role_name" {
  type    = string
  default = null
}
variable "use_ssm" {
  type    = bool
  default = true
}
variable "public_ip" {
  type    = bool
  default = false
}
variable "spot" {
  type    = bool
  default = false
}
variable "down_mode" {
  type    = string
  default = "stop"
}
variable "idle_shutdown_minutes" {
  type    = number
  default = 60
}
variable "budget_monthly_usd" {
  type    = number
  default = null
}
variable "include_storage" {
  type    = bool
  default = true
}
variable "purge_artifacts" {
  type    = bool
  default = false
}
variable "artifact_retention_days" {
  type    = number
  default = 365
}
variable "sse_type" {
  type    = string
  default = "s3"
}
variable "kms_key_id" {
  type    = string
  default = null
}

variable "object_lock_enabled" {
  type    = bool
  default = false
}

variable "object_lock_mode" {
  type    = string
  default = null
}

variable "object_lock_days" {
  type    = number
  default = null
}
