locals {
  ami = var.ami_id != null ? var.ami_id : data.aws_ami.selected[0].id
}

data "aws_ami" "selected" {
  count       = var.ami_id == null ? 1 : 0
  most_recent = true
  owners      = [var.ami_owner]
  filter {
    name   = "name"
    values = [var.ami_name_filter]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

resource "aws_security_group" "build" {
  name        = "${var.name}-build"
  description = "LittleOS build instance: no public inbound management ports"
  vpc_id      = var.vpc_id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = merge(var.tags, { Name = "${var.name}-build" })
}

resource "aws_instance" "build" {
  ami                         = local.ami
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  availability_zone           = var.availability_zone
  vpc_security_group_ids      = [aws_security_group.build.id]
  iam_instance_profile        = var.instance_profile_name
  ebs_optimized               = true
  associate_public_ip_address = var.public_ip

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size = var.root_volume_gb
    volume_type = "gp3"
    encrypted   = true
  }

  dynamic "instance_market_options" {
    for_each = var.spot ? [1] : []
    content {
      market_type = "spot"
      spot_options {
        instance_interruption_behavior = "stop"
        spot_instance_type             = "persistent"
      }
    }
  }

  user_data = <<-EOT
    #!/bin/bash
    set -euo pipefail
    dev="/dev/sdf"
    for _ in $(seq 1 60); do
      if [ -e "$dev" ]; then break; fi
      sleep 2
    done
    if [ -e "$dev" ]; then
      if ! blkid "$dev" >/dev/null 2>&1; then
        mkfs.ext4 -F "$dev"
      fi
      uuid="$(blkid -s UUID -o value "$dev")"
      mkdir -p /mnt/littleos
      if ! grep -q "$uuid" /etc/fstab; then
        echo "UUID=$uuid /mnt/littleos ext4 defaults,nofail 0 2" >> /etc/fstab
      fi
      mount -a
    fi
  EOT

  tags = merge(var.tags, { Name = "${var.name}-build" })
}

resource "aws_volume_attachment" "workspace" {
  device_name  = "/dev/sdf"
  volume_id    = var.workspace_volume_id
  instance_id  = aws_instance.build.id
  force_detach = false
}
