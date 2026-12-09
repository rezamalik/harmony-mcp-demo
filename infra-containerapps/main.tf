# The Jubilee API stand-in (STAND-IN, not Harmony) on Azure Container Apps.
# One resource group, one Container Apps environment (consumption plan, no Log Analytics),
# one container app with Azure-managed HTTPS. No VM, no VNet, no public IP to look after.

locals {
  tags = {
    project      = "harmony-mcp-demo"
    owner        = "reza"
    delete-after = var.delete_after
  }
}

resource "azurerm_resource_group" "demo" {
  name     = "rg-harmony-demo-aca"
  location = var.location
  tags     = local.tags
}

# Consumption plan only. Azure now creates every environment with workload profiles and adds
# the serverless "Consumption" profile; it is declared here so Terraform matches. No Dedicated
# profile, so no management fee. No Log Analytics workspace either: the console log stream
# (az containerapp logs show) is enough for a demo, and a workspace costs money.
resource "azurerm_container_app_environment" "demo" {
  name                = "cae-harmony-demo"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  tags                = local.tags

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
}

# The stand-in's demo login, generated here. It lives only in the Terraform state and as
# Container App secrets; you copy it into your Keychain yourself (see the outputs).
resource "random_string" "standin_username" {
  length  = 12
  upper   = false
  special = false
}

resource "random_password" "standin_password" {
  length  = 32
  special = false
}

resource "azurerm_container_app" "standin" {
  name                         = "ca-harmony-standin"
  container_app_environment_id = azurerm_container_app_environment.demo.id
  resource_group_name          = azurerm_resource_group.demo.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  secret {
    name  = "standin-username"
    value = "demo-${random_string.standin_username.result}"
  }

  secret {
    name  = "standin-password"
    value = random_password.standin_password.result
  }

  ingress {
    external_enabled           = true
    target_port                = 8000
    transport                  = "auto"
    allow_insecure_connections = false # HTTP is redirected to HTTPS

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    # Always one replica: no cold start during the demo, and the stand-in keeps its
    # in-memory policies between calls. Max 1 for the same reason.
    min_replicas = 1
    max_replicas = 1

    container {
      name   = "standin"
      image  = var.standin_image
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name        = "STANDIN_USERNAME"
        secret_name = "standin-username"
      }

      env {
        name        = "STANDIN_PASSWORD"
        secret_name = "standin-password"
      }

      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }

      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }
    }
  }
}
