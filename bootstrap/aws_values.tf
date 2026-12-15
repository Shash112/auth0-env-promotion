# Homes for every tenant-specific value, isolated per environment.
# Terraform creates the CONTAINERS only (empty secrets, placeholder parameters). The real values
# are written by scripts/env_values.py, so no secret ever enters Terraform state or git.
#
#   KMS  alias/auth0-<env>                 one key per environment
#   SM   auth0/<env>/m2m                   Auth0 M2M app used to apply        (dev: used to export)
#   SM   auth0/<env>/m2m-plan              Auth0 M2M app used to plan (may be read-only)
#   SM   auth0/<env>/tenant-secrets        JSON {secret key: value}
#   SSM  /auth0/<env>/domain               tenant domain
#   SSM  /auth0/<env>/overrides            JSON {override key: value}  (SecureString, Advanced tier)

variable "source_environment" {
  description = "Source tenant (export only; never applied)."
  type        = string
  default     = "dev"
}

variable "export_retention_days" {
  description = "Days to keep export snapshots under exports/ in the state bucket."
  type        = number
  default     = 365
}

locals {
  all_envs = concat([var.source_environment], var.target_environments)

  secret_defs = concat(
    [for e in local.all_envs : { key = "${e}-m2m", env = e, name = "auth0/${e}/m2m" }],
    [for e in var.target_environments : { key = "${e}-m2m-plan", env = e, name = "auth0/${e}/m2m-plan" }],
    [for e in var.target_environments : { key = "${e}-tenant-secrets", env = e, name = "auth0/${e}/tenant-secrets" }],
  )
  secrets = { for d in local.secret_defs : d.key => d }
}

resource "aws_kms_key" "env" {
  for_each                = toset(local.all_envs)
  description             = "Auth0 secrets and parameters for ${each.key}"
  enable_key_rotation     = true
  deletion_window_in_days = 14
}

resource "aws_kms_alias" "env" {
  for_each      = aws_kms_key.env
  name          = "alias/auth0-${each.key}"
  target_key_id = each.value.key_id
}

resource "aws_secretsmanager_secret" "env" {
  for_each                = local.secrets
  name                    = each.value.name
  kms_key_id              = aws_kms_key.env[each.value.env].arn
  recovery_window_in_days = 7
}

resource "aws_ssm_parameter" "domain" {
  for_each = toset(local.all_envs)
  name     = "/auth0/${each.key}/domain"
  type     = "String"
  value    = "CHANGE-ME.us.auth0.com"

  lifecycle {
    ignore_changes = [value]
  }
}

resource "aws_ssm_parameter" "overrides" {
  for_each = toset(var.target_environments)
  name     = "/auth0/${each.key}/overrides"
  type     = "SecureString"
  tier     = "Advanced"
  key_id   = aws_kms_key.env[each.key].arn
  value    = "{}"

  lifecycle {
    ignore_changes = [value]
  }
}

# Export snapshots (raw `auth0 tf generate` output) are kept for audit, then expire.
resource "aws_s3_bucket_lifecycle_configuration" "exports" {
  bucket = aws_s3_bucket.state.id

  rule {
    id     = "expire-export-snapshots"
    status = "Enabled"
    filter {
      prefix = "exports/"
    }
    expiration {
      days = var.export_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}

# Attach to the people/group who populate values with scripts/env_values.py.
data "aws_iam_policy_document" "operator" {
  statement {
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue", "secretsmanager:DescribeSecret"]
    resources = [for s in aws_secretsmanager_secret.env : s.arn]
  }
  statement {
    actions   = ["ssm:GetParameter", "ssm:PutParameter"]
    resources = concat([for p in aws_ssm_parameter.domain : p.arn], [for p in aws_ssm_parameter.overrides : p.arn])
  }
  statement {
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [for k in aws_kms_key.env : k.arn]
  }
}

resource "aws_iam_policy" "operator" {
  name   = "${var.role_prefix}-value-operators"
  policy = data.aws_iam_policy_document.operator.json
}

output "operator_policy_arn" {
  description = "Attach to the people/group allowed to run env_values.py put-* commands."
  value       = aws_iam_policy.operator.arn
}
