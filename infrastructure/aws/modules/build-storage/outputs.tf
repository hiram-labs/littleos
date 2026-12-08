output "volume_id" {
  value = aws_ebs_volume.workspace.id
}

output "availability_zone" {
  value = aws_ebs_volume.workspace.availability_zone
}
