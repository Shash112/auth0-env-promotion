# Credentials are normally supplied through the environment:
#   AUTH0_CLIENT_ID / AUTH0_CLIENT_SECRET (or TF_VAR_auth0_client_secret)
# so they never land in files or in git. The pipeline fetches them from AWS (scripts/env_values.py).
provider "auth0" {
  domain        = var.auth0_domain
  client_id     = var.auth0_client_id
  client_secret = var.auth0_client_secret
}
