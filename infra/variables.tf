variable "subscription_id" {
  description = "Azure subscription ID. Read it with: az account show --query id -o tsv"
  type        = string
}

variable "ssh_allowed_ip" {
  description = "Your public IPv4 address; only it may use SSH. Look it up with: curl -s https://ifconfig.me"
  type        = string

  validation {
    condition     = can(cidrhost("${var.ssh_allowed_ip}/32", 0))
    error_message = "Give one IPv4 address, for example 203.0.113.7."
  }
}

variable "budget_email" {
  description = "Who gets the budget alert at 80% of the monthly amount."
  type        = string
}

variable "location" {
  description = "Azure region. West Europe (Amsterdam), where Harmony's own API runs."
  type        = string
  default     = "westeurope"
}

variable "vm_size" {
  description = "2 vCPU, 1 GB burstable AMD. Needs Basv2-family quota in the region."
  type        = string
  default     = "Standard_B2ats_v2"
}

variable "admin_username" {
  type    = string
  default = "azureuser"
}

variable "ssh_public_key_path" {
  description = "Only the PUBLIC key is read."
  type        = string
  default     = "~/.ssh/id_ed25519.pub"
}

variable "standin_image" {
  description = "The stand-in image on GitHub Container Registry (the package must be public)."
  type        = string
  default     = "ghcr.io/rezamalik/harmony-mcp-demo-standin:edge"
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

variable "autostart_time" {
  description = "When the runbook starts the VM, once (RFC 3339 with the Amsterdam offset)."
  type        = string
  default     = "2026-12-11T08:00:00+01:00"
}
