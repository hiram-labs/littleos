resource "aws_ebs_volume" "workspace" {
  availability_zone = var.availability_zone
  size              = var.size_gb
  type              = var.volume_type
  iops              = var.iops
  throughput        = var.throughput
  encrypted         = true
  tags              = merge(var.tags, { Name = "${var.name}-workspace" })
}
