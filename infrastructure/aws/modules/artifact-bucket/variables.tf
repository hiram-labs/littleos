variable "bucket" {
  type = string
}

variable "sse_type" {
  type    = string
  default = "s3"
}

variable "kms_key_id" {
  type    = string
  default = null
}

variable "retention_days" {
  type    = number
  default = 365
}

variable "object_lock_enabled" {
  type    = bool
  default = false
}

variable "object_lock_mode" {
  type    = string
  default = null
}

variable "object_lock_days" {
  type    = number
  default = null
}

variable "force_destroy" {
  type    = bool
  default = false
}

variable "tags" {
  type    = map(string)
  default = {}
}
