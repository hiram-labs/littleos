variable "name" {
  type = string
}

variable "artifact_bucket_arn" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}
