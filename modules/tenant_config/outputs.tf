# locals are defined in the generated auth0_outputs.tf

output "client_ids" {
  description = "Client display name -> client_id in THIS tenant (apps must be repointed to these after cloning)."
  value       = local.client_ids
}

output "resource_server_ids" {
  value = local.resource_server_ids
}

output "connection_ids" {
  value = local.connection_ids
}

output "role_ids" {
  value = local.role_ids
}

output "organization_ids" {
  value = local.organization_ids
}

output "action_ids" {
  value = local.action_ids
}
