variable "name" {
  type = string
}

variable "availability_zone" {
  type = string
}

variable "size_gb" {
  type = number
}

variable "volume_type" {
  type = string
}

variable "iops" {
  type    = number
  default = null
}

variable "throughput" {
  type    = number
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
