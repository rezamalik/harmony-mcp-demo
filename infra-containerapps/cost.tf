# A monthly budget on the resource group, with an email at 80%.
# A budget only alerts; it does not stop anything. Teardown: terraform destroy.
resource "azurerm_consumption_budget_resource_group" "demo" {
  name              = "budget-harmony-demo-aca"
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
