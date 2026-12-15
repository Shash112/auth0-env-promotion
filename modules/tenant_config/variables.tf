variable "environment" {
  description = "Logical environment name (dev, sit, pre, prod)."
  type        = string
}

variable "tenant_domain" {
  description = "Domain of the tenant being managed. scripts/transform.py rewrites the source tenant's domain in exported config to this value."
  type        = string
}

variable "secrets" {
  description = "Tenant-specific secret values keyed by '<resource address>.<attribute path>' (see config/secrets.catalog.json). Injected from CI environment secrets; never committed."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "overrides" {
  description = "Per-environment values for attributes that differ between tenants, keyed like secrets (see config/overrides.catalog.json). Anything not overridden keeps the exported source value."
  type        = any
  default     = {}
}
