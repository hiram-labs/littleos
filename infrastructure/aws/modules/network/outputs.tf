output "vpc_id" {
  value = local.vpc_id
}

output "subnet_id" {
  value = local.create ? aws_subnet.private[0].id : var.existing_subnet_id
}

output "availability_zone" {
  value = local.az
}

output "nat_gateway_id" {
  value = local.create && var.egress == "nat_gateway" ? aws_nat_gateway.this[0].id : null
}
