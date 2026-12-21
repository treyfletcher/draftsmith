variable "aws_region" {
  description = "Region of the state bucket, and of the demo's function, table and log group. Must equal the demo root's aws_region."
  type        = string
  default     = "us-east-1"
  nullable    = false
}

variable "name_prefix" {
  description = "Prefix of every name, and the value of the project cost tag (R91). Must equal the demo root's."
  type        = string
  default     = "draftsmith-demo"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,30}$", var.name_prefix))
    error_message = "name_prefix must match ^[a-z][a-z0-9-]{2,30}$."
  }
}

variable "create_oidc_provider" {
  description = "Create the GitHub Actions OIDC provider. An account holds at most one; set false to look up the existing one."
  type        = bool
  default     = true
  nullable    = false
}

variable "github_oidc_subjects" {
  description = "Exact OIDC subjects of this repository's jobs in the hosted-demo environment (R82). No wildcards."
  type        = list(string)
  nullable    = false

  validation {
    condition     = length(var.github_oidc_subjects) > 0 && alltrue([for subject in var.github_oidc_subjects : startswith(subject, "repo:") && !strcontains(subject, "*") && !strcontains(subject, "?")])
    error_message = "github_oidc_subjects must be a non-empty list of exact subjects, each beginning repo: and containing no * or ?."
  }
}

variable "custom_domain" {
  description = "The demo's own hostname (R90), a strict subdomain of route53_zone_name; empty for none."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = var.custom_domain == "" || (var.route53_zone_name != "" && can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?[.])+[a-z0-9-]+$", var.custom_domain)) && endswith(var.custom_domain, ".${var.route53_zone_name}"))
    error_message = "custom_domain must be empty, or a lower-case hostname strictly inside route53_zone_name (not the zone apex), with route53_zone_name set."
  }
}

variable "route53_zone_name" {
  description = "Name of the public Route 53 hosted zone that holds custom_domain (R90); empty for none."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = var.route53_zone_name == "" || can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?[.])+[a-z0-9-]+$", var.route53_zone_name))
    error_message = "route53_zone_name must be empty or a lower-case domain name without a trailing dot."
  }
}

variable "distribution_id" {
  description = "Id of the demo's distribution, set at the second application (R90-R92): alias records, the pinned deploy policy and the cost-tag activation. Empty before the first deploy."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = var.distribution_id == "" || can(regex("^[A-Z0-9]{1,64}$", var.distribution_id))
    error_message = "distribution_id must be empty or a CloudFront distribution id (the demo root's distribution_id output)."
  }
}

variable "demo_budget_amount" {
  description = "Monthly amount of the demo's tag-filtered budget, in USD (R85). No default; never committed."
  type        = number
  nullable    = false

  validation {
    condition     = var.demo_budget_amount > 0
    error_message = "demo_budget_amount must be greater than zero."
  }
}

variable "budget_alert_email" {
  description = "Address the demo budget notifies (R85). No default; never committed."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$", var.budget_alert_email))
    error_message = "budget_alert_email must be an email address."
  }
}
