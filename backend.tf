# Partial configuration: bucket / key / region / lock table come from
# environments/<env>/backend.hcl, so every tenant gets its own state file.
#   terraform init -reconfigure -backend-config=environments/<env>/backend.hcl
terraform {
  backend "s3" {}
}
