variable "subscription_id" {
  description = "Azure subscription ID. Read it with: az account show --query id -o tsv"
  type        = string
}

variable "budget_email" {
  description = "Who gets the budget alert at 80% of the monthly amount."
  type        = string
}

variable "location" {
  description = <<-EOT
    Azure region. Sweden Central: West Europe (Amsterdam, where Harmony's API runs) refused
    this subscription on 9 Dec 2026 with RequestDisallowedByAzure ("not accepting new customers").
  EOT
  type        = string
  default     = "swedencentral"
}

variable "standin_image" {
  description = <<-EOT
    The stand-in image on GitHub Container Registry (public package), pinned to a release so a
    new push to :edge cannot change what runs. CI pushes the version tag when the release is tagged.
  EOT
  type        = string
  default     = "ghcr.io/rezamalik/harmony-mcp-demo-standin:0.2.0"

  validation {
    condition     = !endswith(var.standin_image, ":edge") && !endswith(var.standin_image, ":latest")
    error_message = "Pin the image to a version tag or a digest, not :edge or :latest."
  }
}

variable "budget_amount" {
  description = "Monthly budget for the resource group, in the subscription's billing currency."
  type        = number
  default     = 10
}

variable "budget_start" {
  description = "First day of the budget's first month (Azure requires the first of a month)."
  type        = string
  default     = "2026-12-01T00:00:00Z"
}

variable "delete_after" {
  description = "Tag value: the date after which everything here may be deleted."
  type        = string
  default     = "2026-12-12"
}
