variable "name" {
  type = string
}

variable "budget_usd" {
  type    = number
  default = null
}

variable "notification_email" {
  type    = string
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
