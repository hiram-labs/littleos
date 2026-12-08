variable "name" {
  type = string
}

variable "mode" {
  type = string
}

variable "egress" {
  type = string
}

variable "s3_gateway_endpoint" {
  type = bool
}

variable "vpc_cidr" {
  type = string
}

variable "subnet_cidr" {
  type = string
}

variable "availability_zone" {
  type = string
}

variable "existing_subnet_id" {
  type    = string
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
