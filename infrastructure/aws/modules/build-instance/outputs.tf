output "instance_id" {
  value = aws_instance.build.id
}

output "ami_id" {
  value = local.ami
}

output "availability_zone" {
  value = aws_instance.build.availability_zone
}

output "security_group_id" {
  value = aws_security_group.build.id
}

output "private_ip" {
  value = aws_instance.build.private_ip
}
