variable "environment" {
  description = "Logical environment name (dev, sit, pre, prod). Informational; state separation is done by the backend key."
  type        = string
}

variable "auth0_domain" {
  description = "Domain of the TARGET Auth0 tenant this run manages, e.g. my-tenant.us.auth0.com or sit.cic-demo-platform.auth0app.com."
  type        = string
}

variable "auth0_client_id" {
  description = "Client ID of the M2M application Terraform uses on the target tenant. Falls back to AUTH0_CLIENT_ID."
  type        = string
  default     = null
}

variable "auth0_client_secret" {
  description = "Client secret of that M2M application. Prefer TF_VAR_auth0_client_secret or AUTH0_CLIENT_SECRET."
  type        = string
  default     = null
  sensitive   = true
}

variable "secrets" {
  description = "Tenant-specific secrets (JSON object) from AWS Secrets Manager (auth0/<env>/tenant-secrets), passed as TF_VAR_secrets by scripts/env_values.py."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "overrides" {
  description = "Per-environment non-secret overrides; from AWS SSM (/auth0/<env>/overrides), passed as TF_VAR_overrides by scripts/env_values.py."
  type        = any
  default     = {}
}
