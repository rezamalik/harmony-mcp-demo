output "standin_url" {
  description = "Put this in HARMONY_STANDIN_URL (with the trailing slash)."
  value       = "https://${azurerm_container_app.standin.ingress[0].fqdn}/"
}

output "health_url" {
  value = "https://${azurerm_container_app.standin.ingress[0].fqdn}/health"
}

output "standin_username" {
  value     = "demo-${random_string.standin_username.result}"
  sensitive = true
}

output "standin_password" {
  value     = random_password.standin_password.result
  sensitive = true
}

output "keychain_command" {
  description = "Copies the generated login into your Keychain; the password is typed at the prompt."
  value       = "terraform -chdir=infra-containerapps output -raw standin_password | pbcopy && security add-generic-password -s harmony-standin-hosted -a \"$(terraform -chdir=infra-containerapps output -raw standin_username)\" -U -w"
}

output "restart_command" {
  description = "Restarts the running revision (same image, same secrets)."
  value       = "az containerapp revision restart -g ${azurerm_resource_group.demo.name} -n ${azurerm_container_app.standin.name} --revision ${azurerm_container_app.standin.latest_revision_name}"
}
