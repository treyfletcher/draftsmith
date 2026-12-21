# What the edge needs and the pipeline may not manage: the origin access
# control (R77, R81), and, for a custom hostname only, the certificate and the
# DNS records (R90). The deploy role can read the first two and change none of
# them (R83).

resource "aws_cloudfront_origin_access_control" "function" {
  name                              = "${var.name_prefix}-function"
  description                       = "Signs CloudFront's requests to the draftsmith demo's Function URL."
  origin_access_control_origin_type = "lambda"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# --- Custom hostname (R90) ---------------------------------------------------
#
# Nothing below is created when custom_domain is empty. The zone is looked up,
# never created or managed, and every record refuses to overwrite one that
# already exists.

data "aws_route53_zone" "demo" {
  count = local.custom_hostname ? 1 : 0

  name         = var.route53_zone_name
  private_zone = false

  lifecycle {
    postcondition {
      condition     = self.zone_id != "" && !self.private_zone
      error_message = "route53_zone_name does not name a public hosted zone in this account."
    }
  }
}

# Exactly custom_domain: no wildcard, no other name.
resource "aws_acm_certificate" "demo" {
  count    = local.custom_hostname ? 1 : 0
  provider = aws.us_east_1

  domain_name       = var.custom_domain
  validation_method = "DNS"
}

locals {
  certificate_validation = local.custom_hostname ? one(aws_acm_certificate.demo[0].domain_validation_options) : null
}

resource "aws_route53_record" "certificate_validation" {
  count = local.custom_hostname ? 1 : 0

  zone_id         = data.aws_route53_zone.demo[0].zone_id
  name            = local.certificate_validation.resource_record_name
  type            = local.certificate_validation.resource_record_type
  records         = [local.certificate_validation.resource_record_value]
  ttl             = 300
  allow_overwrite = false
}

# Waits for issuance, so the certificate output is usable when apply returns.
resource "aws_acm_certificate_validation" "demo" {
  count    = local.custom_hostname ? 1 : 0
  provider = aws.us_east_1

  certificate_arn         = aws_acm_certificate.demo[0].arn
  validation_record_fqdns = [aws_route53_record.certificate_validation[0].fqdn]
}

# --- The demo's distribution, at the second application (R90, R92) -----------
#
# Read, never managed: the bootstrap refuses to continue unless the
# distribution carries the demo's cost tag and, for a custom hostname, already
# lists it among its aliases.

data "aws_cloudfront_distribution" "demo" {
  count = local.pinned ? 1 : 0

  id = var.distribution_id

  lifecycle {
    postcondition {
      condition     = lookup(self.tags, local.cost_tag_key, "") == var.name_prefix
      error_message = "distribution_id names a distribution that does not carry the demo's project tag."
    }

    postcondition {
      condition     = !local.custom_hostname || contains(self.aliases, var.custom_domain)
      error_message = "distribution_id names a distribution that does not list custom_domain among its aliases."
    }
  }
}

resource "aws_route53_record" "alias_a" {
  count = local.custom_hostname && local.pinned ? 1 : 0

  zone_id         = data.aws_route53_zone.demo[0].zone_id
  name            = var.custom_domain
  type            = "A"
  allow_overwrite = false

  alias {
    name                   = data.aws_cloudfront_distribution.demo[0].domain_name
    zone_id                = data.aws_cloudfront_distribution.demo[0].hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "alias_aaaa" {
  count = local.custom_hostname && local.pinned ? 1 : 0

  zone_id         = data.aws_route53_zone.demo[0].zone_id
  name            = var.custom_domain
  type            = "AAAA"
  allow_overwrite = false

  alias {
    name                   = data.aws_cloudfront_distribution.demo[0].domain_name
    zone_id                = data.aws_cloudfront_distribution.demo[0].hosted_zone_id
    evaluate_target_health = false
  }
}
