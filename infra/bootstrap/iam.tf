# The two roles (R81-R84) and the GitHub OIDC provider the deploy role trusts.
# Their policy documents are the three templates under policies/, which render
# to valid JSON (R81).

resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 1 : 0

  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# An account holds at most one provider for this URL; when it already exists
# it is looked up, never adopted or changed.
data "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 0 : 1

  url = "https://token.actions.githubusercontent.com"
}

locals {
  oidc_provider_arn = one(concat(aws_iam_openid_connect_provider.github[*].arn, data.aws_iam_openid_connect_provider.github[*].arn))

  # The deploy policy (R83) in one of R92's two renderings. The template is
  # valid JSON with every statement in it; three statements exist in only one
  # stage and are dropped here by Sid, the only logic outside the template:
  #   CreateTaggedDistribution, TagDistributionOnCreate
  #                            — before pinning only (distribution_id empty);
  #   DemoCertificateRead      — only when a custom hostname is configured.
  # The distribution statement's resource is distribution/* before pinning
  # and distribution/<distribution_id> after; its tag condition stays.
  deploy_policy_template = jsondecode(templatefile("${path.module}/policies/deploy-role.json.tftpl", {
    partition                = local.partition
    region                   = var.aws_region
    account_id               = local.account_id
    name_prefix              = var.name_prefix
    state_bucket             = aws_s3_bucket.state.bucket
    execution_role_arn       = aws_iam_role.execution.arn
    origin_access_control_id = aws_cloudfront_origin_access_control.function.id
    certificate_arn          = local.custom_hostname ? aws_acm_certificate.demo[0].arn : ""
    distribution_id          = local.pinned ? var.distribution_id : "*"
  }))

  deploy_policy_dropped_sids = concat(
    local.pinned ? ["CreateTaggedDistribution", "TagDistributionOnCreate"] : [],
    local.custom_hostname ? [] : ["DemoCertificateRead"],
  )

  deploy_policy = jsonencode(merge(local.deploy_policy_template, {
    Statement = [for statement in local.deploy_policy_template.Statement : statement if !contains(local.deploy_policy_dropped_sids, statement.Sid)]
  }))
}

# --- Deploy role (R82, R83, R92) ---------------------------------------------

resource "aws_iam_role" "deploy" {
  name                 = "${var.name_prefix}-deploy"
  description          = "Assumed by the hosted-demo deploy workflow on main, through GitHub OIDC only."
  max_session_duration = 3600

  assume_role_policy = templatefile("${path.module}/policies/deploy-trust.json.tftpl", {
    oidc_provider_arn    = local.oidc_provider_arn
    github_oidc_subjects = jsonencode(var.github_oidc_subjects)
  })
}

resource "aws_iam_role_policy" "deploy" {
  name   = "${var.name_prefix}-deploy"
  role   = aws_iam_role.deploy.id
  policy = local.deploy_policy
}

# --- Execution role (R84) ----------------------------------------------------
#
# Trusted by Lambda only; five actions on the table and the log group, and no
# model permission of any kind (the provider lock's IAM layer).

resource "aws_iam_role" "execution" {
  name        = "${var.name_prefix}-exec"
  description = "The hosted demo function's role: its session table and its log group, nothing else."

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "LambdaOnly"
        Effect    = "Allow"
        Principal = { Service = "lambda.amazonaws.com" }
        Action    = "sts:AssumeRole"
      },
    ]
  })
}

resource "aws_iam_role_policy" "execution" {
  name = "${var.name_prefix}-exec"
  role = aws_iam_role.execution.id
  policy = templatefile("${path.module}/policies/execution-role.json.tftpl", {
    partition   = local.partition
    region      = var.aws_region
    account_id  = local.account_id
    name_prefix = var.name_prefix
  })
}
