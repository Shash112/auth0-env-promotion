# tenant_config

Tenant-agnostic Auth0 configuration. Files named `auth0_*.tf` here are produced by
`scripts/transform.py` from an `auth0 tf generate` export (one file per resource
type, cross-resource IDs rewritten to Terraform references). Do not hand-edit those
files; re-run the export instead. Hand-written files (`versions.tf`, `variables.tf`,
`*_override.tf`) are never touched by the transform.
