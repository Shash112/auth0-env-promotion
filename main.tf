# All tenant configuration lives in the shared module. The same code is applied
# to every environment; only the backend.hcl state key and the per-environment values fetched from AWS differ.
module "tenant_config" {
  source = "./modules/tenant_config"

  environment   = var.environment
  tenant_domain = var.auth0_domain
  secrets       = var.secrets
  overrides     = var.overrides
}
