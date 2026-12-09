terraform {
  required_version = ">= 1.9"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # State stays local (terraform.tfstate, git-ignored): a one-person demo for a few days.
  # A real set-up keeps state in an Azure Storage account, with locking. See the README.
}

# Authenticated through your Azure CLI login (`az login`): no secrets in this repo.
provider "azurerm" {
  features {}
  subscription_id = var.subscription_id

  # The resource providers this needs (Compute, Network, DevTestLab, Consumption) are
  # registered once by hand, so Terraform does not register anything during plan.
  resource_provider_registrations = "none"
}
