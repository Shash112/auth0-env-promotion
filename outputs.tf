output "environment" {
  value = var.environment
}

output "tenant_domain" {
  value = var.auth0_domain
}

output "client_ids" {
  description = "Client name -> client_id in this tenant."
  value       = module.tenant_config.client_ids
}

output "resource_server_ids" {
  value = module.tenant_config.resource_server_ids
}

output "connection_ids" {
  value = module.tenant_config.connection_ids
}

output "role_ids" {
  value = module.tenant_config.role_ids
}

output "organization_ids" {
  value = module.tenant_config.organization_ids
}

output "action_ids" {
  value = module.tenant_config.action_ids
}
