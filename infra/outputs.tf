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
