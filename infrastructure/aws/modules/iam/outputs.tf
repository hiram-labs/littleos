output "role_arn" {
  value = aws_iam_role.build.arn
}

output "instance_profile_name" {
  value = aws_iam_instance_profile.build.name
}
