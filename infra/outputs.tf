output "standin_url" {
  description = "The hosted stand-in, behind HTTPS."
  value       = "https://${local.fqdn}"
}

output "health_url" {
  value = "https://${local.fqdn}/health"
}

output "ssh_command" {
  value = "ssh ${var.admin_username}@${local.fqdn}"
}

output "standin_username" {
  description = "The hosted stand-in's demo login (fake service, but not public)."
  value       = local.standin_username
  sensitive   = true
}

output "standin_password" {
  value     = random_password.standin_password.result
  sensitive = true
}

output "start_command" {
  description = "Start the VM by hand (after the nightly shutdown)."
  value       = "az vm start -g ${azurerm_resource_group.demo.name} -n ${azurerm_linux_virtual_machine.standin.name}"
}

output "runbook_start_command" {
  description = "Run the start runbook by hand, as the schedule will."
  value       = "az automation runbook start -g ${azurerm_resource_group.demo.name} --automation-account-name ${azurerm_automation_account.demo.name} -n ${azurerm_automation_runbook.start_vm.name}"
}
