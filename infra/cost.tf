# Cost control 1: switch the VM off every night at 23:00 Amsterdam time.
# Start it again with: az vm start -g rg-harmony-demo-weu -n vm-harmony-demo-weu
resource "azurerm_dev_test_global_vm_shutdown_schedule" "nightly" {
  virtual_machine_id    = azurerm_linux_virtual_machine.standin.id
  location              = azurerm_resource_group.demo.location
  enabled               = true
  daily_recurrence_time = "2300"
  timezone              = "W. Europe Standard Time" # Windows time zone ID for Europe/Amsterdam
  tags                  = local.tags

  notification_settings {
    enabled = false
  }
}

# Cost control 2: a monthly budget on the resource group, with an email at 80%.
# A budget only alerts; it does not stop anything.
resource "azurerm_consumption_budget_resource_group" "demo" {
  name              = "budget-harmony-demo"
  resource_group_id = azurerm_resource_group.demo.id
  amount            = var.budget_amount
  time_grain        = "Monthly"

  time_period {
    start_date = var.budget_start
  }

  notification {
    enabled        = true
    threshold      = 80
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_email]
  }
}
