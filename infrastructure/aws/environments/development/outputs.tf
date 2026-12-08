output "instance_id" {
  value = module.build_instance.instance_id
}

output "instance_type" {
  value = var.instance_type
}

output "ami_id" {
  value = module.build_instance.ami_id
}

output "availability_zone" {
  value = module.build_instance.availability_zone
}

output "workspace_volume_id" {
  value = module.build_storage.volume_id
}

output "artifact_bucket" {
  value = module.artifact_bucket.bucket
}

output "subnet_id" {
  value = module.network.subnet_id
}

output "security_group_id" {
  value = module.build_instance.security_group_id
}

output "instance_profile_name" {
  value = module.iam.instance_profile_name
}

output "nat_gateway_id" {
  value = module.network.nat_gateway_id
}
