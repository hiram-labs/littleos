variable "name" {
  type = string
}

variable "instance_type" {
  type = string
}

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

variable "subnet_id" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "availability_zone" {
  type = string
}

variable "root_volume_gb" {
  type = number
}

variable "workspace_volume_id" {
  type = string
}

variable "instance_profile_name" {
  type = string
}

variable "spot" {
  type    = bool
  default = false
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "public_ip" {
  type    = bool
  default = false
}
