# GitHub Actions -> AWS via OIDC. No static AWS keys and no secrets stored in GitHub.
#
# Roles (named so the workflows can derive the ARN from the account id):
#   <prefix>-<env>-plan    assumed by plan jobs (PRs and main). Reads that env's state + values.
#   <prefix>-<env>-apply   assumed ONLY by jobs running in GitHub environment "<env>"
#                          (pre/prod have required reviewers there). Also writes that env's state.
#   <prefix>-<source>-export  assumed by the export workflow on main. Reads the source tenant's
#                          credentials and writes snapshots under exports/<source>/.
# Every role can read only its own environment's secrets, parameters, KMS key and state path.

variable "github_repo" {
  description = "owner/repo allowed to assume the roles. Leave empty to skip OIDC resources."
  type        = string
  default     = ""
}

variable "github_sub_prefix" {
  description = "OIDC subject prefix. Empty = classic repo:owner/repo."
  type        = string
  default     = ""
}

variable "target_environments" {
  description = "Environments the pipeline deploys to, in promotion order."
  type        = list(string)
  default     = ["sit", "pre", "prod"]
}

variable "create_oidc_provider" {
  description = "Create the GitHub OIDC provider. Set false if the AWS account already has one."
  type        = bool
  default     = true
}

variable "role_prefix" {
  type    = string
  default = "auth0-terraform"
}

locals {
  oidc_enabled = var.github_repo != ""
  repo         = var.github_repo

  sub_prefix   = var.github_sub_prefix != "" ? var.github_sub_prefix : "repo:${var.github_repo}"
  roles = local.oidc_enabled ? merge(
    { for e in var.target_environments : "${e}-plan" => {
      env  = e
      kind = "plan"
      subs = ["${local.sub_prefix}:pull_request", "${local.sub_prefix}:ref:refs/heads/main"]
    } },
    { for e in var.target_environments : "${e}-apply" => {
      env  = e
      kind = "apply"
      subs = ["${local.sub_prefix}:environment:${e}"]
    } },
    { "${var.source_environment}-export" = {
      env  = var.source_environment
      kind = "export"
      subs = ["${local.sub_prefix}:ref:refs/heads/main"]
    } },
  ) : {}
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = local.oidc_enabled && var.create_oidc_provider ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_openid_connect_provider" "github" {
  count = local.oidc_enabled && !var.create_oidc_provider ? 1 : 0
  url   = "https://token.actions.githubusercontent.com"
}

locals {
  oidc_arn = local.oidc_enabled ? (var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn) : ""
}

data "aws_iam_policy_document" "trust" {
  for_each = local.roles
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = each.value.subs
    }
  }
}

data "aws_iam_policy_document" "access" {
  for_each = local.roles

  # --- Terraform state (plan/apply only)
  dynamic "statement" {
    for_each = each.value.kind == "export" ? [] : [1]
    content {
      sid       = "ListStateBucket"
      actions   = ["s3:ListBucket"]
      resources = [aws_s3_bucket.state.arn]
      condition {
        test     = "StringLike"
        variable = "s3:prefix"
        values   = ["auth0/${each.value.env}/*"]
      }
    }
  }

  dynamic "statement" {
    for_each = each.value.kind == "export" ? [] : [1]
    content {
      sid       = "ReadState"
      actions   = ["s3:GetObject"]
      resources = ["${aws_s3_bucket.state.arn}/auth0/${each.value.env}/*"]
    }
  }

  dynamic "statement" {
    for_each = each.value.kind == "apply" ? [1] : []
    content {
      sid       = "WriteState"
      actions   = ["s3:PutObject", "s3:DeleteObject"]
      resources = ["${aws_s3_bucket.state.arn}/auth0/${each.value.env}/*"]
    }
  }

  dynamic "statement" {
    for_each = each.value.kind == "export" ? [] : [1]
    content {
      sid       = "StateLock"
      actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"]
      resources = [aws_dynamodb_table.locks.arn]
    }
  }

  # --- Export snapshots (export only)
  dynamic "statement" {
    for_each = each.value.kind == "export" ? [1] : []
    content {
      sid       = "WriteExportSnapshots"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.state.arn}/exports/${each.value.env}/*"]
    }
  }

  # --- Tenant-specific values of THIS environment only
  statement {
    sid     = "ReadEnvSecrets"
    actions = ["secretsmanager:GetSecretValue"]
    resources = compact([
      aws_secretsmanager_secret.env[each.value.kind == "plan" ? "${each.value.env}-m2m-plan" : "${each.value.env}-m2m"].arn,
      each.value.kind == "export" ? "" : aws_secretsmanager_secret.env["${each.value.env}-tenant-secrets"].arn,
    ])
  }

  statement {
    sid     = "ReadEnvParameters"
    actions = ["ssm:GetParameter"]
    resources = compact([
      aws_ssm_parameter.domain[each.value.env].arn,
      each.value.kind == "export" ? "" : aws_ssm_parameter.overrides[each.value.env].arn,
    ])
  }

  statement {
    sid       = "DecryptEnvKey"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.env[each.value.env].arn]
  }
}

resource "aws_iam_role" "ci" {
  for_each           = local.roles
  name               = "${var.role_prefix}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.trust[each.key].json
}

resource "aws_iam_role_policy" "ci" {
  for_each = local.roles
  name     = "env-access"
  role     = aws_iam_role.ci[each.key].id
  policy   = data.aws_iam_policy_document.access[each.key].json
}

output "ci_role_arns" {
  description = "Role ARNs. Workflows derive them from the account id; this is for reference."
  value       = { for k, r in aws_iam_role.ci : k => r.arn }
}
