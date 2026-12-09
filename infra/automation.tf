# Automatic start before the interview: Azure Automation runs a small runbook once, on
# Friday 11 December 2026 at 08:00 Europe/Amsterdam, after the nightly 23:00 shutdown.
# Cost: the Basic Automation account is free up to 500 job minutes a month; this uses ~2.

resource "azurerm_automation_account" "demo" {
  name                = "aa-harmony-demo-weu"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  sku_name            = "Basic"
  tags                = local.tags

  # No shared keys: the runbook signs in only with its managed identity.
  local_authentication_enabled = false

  identity {
    type = "SystemAssigned"
  }
}

# Least privilege: a role that can only read a VM and start it (not stop, change or delete),
# assigned on this one VM only.
resource "azurerm_role_definition" "start_vm" {
  name        = "Harmony demo: start VM only"
  scope       = azurerm_resource_group.demo.id
  description = "Read and start virtual machines. Nothing else."

  permissions {
    actions = [
      "Microsoft.Compute/virtualMachines/read",
      "Microsoft.Compute/virtualMachines/instanceView/read",
      "Microsoft.Compute/virtualMachines/start/action",
    ]
  }

  assignable_scopes = [azurerm_resource_group.demo.id]
}

resource "azurerm_role_assignment" "automation_starts_vm" {
  scope              = azurerm_linux_virtual_machine.standin.id
  role_definition_id = azurerm_role_definition.start_vm.role_definition_resource_id
  principal_id       = azurerm_automation_account.demo.identity[0].principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_automation_runbook" "start_vm" {
  name                    = "Start-StandinVm"
  location                = azurerm_resource_group.demo.location
  resource_group_name     = azurerm_resource_group.demo.name
  automation_account_name = azurerm_automation_account.demo.name
  runbook_type            = "PowerShell"
  log_progress            = false
  log_verbose             = false
  description             = "Starts the stand-in VM and waits until it runs."
  tags                    = local.tags

  content = templatefile("${path.module}/start-vm.ps1.tftpl", {
    vm_id = azurerm_linux_virtual_machine.standin.id
  })
}

resource "azurerm_automation_schedule" "interview_morning" {
  name                    = "interview-morning"
  resource_group_name     = azurerm_resource_group.demo.name
  automation_account_name = azurerm_automation_account.demo.name
  frequency               = "OneTime"
  start_time              = var.autostart_time
  timezone                = "Europe/Amsterdam"
  description             = "Start the stand-in before the 09:30 interview."
}

resource "azurerm_automation_job_schedule" "start_vm_interview_morning" {
  resource_group_name     = azurerm_resource_group.demo.name
  automation_account_name = azurerm_automation_account.demo.name
  runbook_name            = azurerm_automation_runbook.start_vm.name
  schedule_name           = azurerm_automation_schedule.interview_morning.name

  # The identity must be allowed to start the VM before the job can run.
  depends_on = [azurerm_role_assignment.automation_starts_vm]
}
