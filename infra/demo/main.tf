# The demo's resources: exactly these seven (R74), plus data sources that look
# up CloudFront's managed policies by name. No IAM resource, no origin access
# control, no certificate and no DNS record is declared here.

locals {
  # The Function URL's host, for the distribution's single origin.
  function_url_host = trimsuffix(trimprefix(aws_lambda_function_url.demo.function_url, "https://"), "/")

  # Used when a custom hostname is set (R78): that one name, with the
  # certificate the bootstrap issued for it.
  aliases = var.custom_domain == "" ? [] : [var.custom_domain]
}

# --- Session table (R75) -----------------------------------------------------
#
# Key and TTL attribute names equal PARTITION_KEY and TTL_ATTRIBUTE in
# draftsmith/web/dynamo.py. The data is disposable and must not outlive its
# TTL in a backup, so point-in-time recovery and deletion protection are off.

resource "aws_dynamodb_table" "sessions" {
  name                        = "${var.name_prefix}-sessions"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "session_id"
  deletion_protection_enabled = false

  attribute {
    name = "session_id"
    type = "S"
  }

  on_demand_throughput {
    max_read_request_units  = var.max_read_request_units
    max_write_request_units = var.max_write_request_units
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = false
  }
}

# --- Function (R76) ----------------------------------------------------------
#
# The log group exists before the function, because the function names it in
# its logging configuration; so Lambda never auto-creates a group that keeps
# records forever.

resource "aws_cloudwatch_log_group" "function" {
  name              = "/aws/lambda/${var.name_prefix}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "demo" {
  function_name    = var.name_prefix
  role             = var.execution_role_arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "lambda_handler.handler"
  filename         = var.package_path
  source_code_hash = filebase64sha256(var.package_path)

  # Literals, not variables (R76, R79).
  memory_size = 512
  timeout     = 10

  # Never unset: 0 is the kill switch, and it throttles every invocation
  # before any code runs (R79).
  reserved_concurrent_executions = var.demo_enabled ? var.reserved_concurrency : 0

  # Exactly one key (R76).
  environment {
    variables = {
      DRAFTSMITH_SESSIONS_TABLE = aws_dynamodb_table.sessions.name
    }
  }

  logging_config {
    log_format            = "JSON"
    application_log_level = "WARN"
    system_log_level      = "WARN"
    log_group             = aws_cloudwatch_log_group.function.name
  }
}

# --- CloudFront is the only way in (R77) -------------------------------------
#
# The Function URL accepts only IAM-signed requests. The function's resource
# policy is exactly these two statements, each for the CloudFront service
# principal acting for this one distribution. CloudFront signs with the origin
# access control the bootstrap created, which this root only references.

resource "aws_lambda_function_url" "demo" {
  function_name      = aws_lambda_function.demo.function_name
  authorization_type = "AWS_IAM"
  invoke_mode        = "BUFFERED"
}

resource "aws_lambda_permission" "cloudfront_invoke_url" {
  statement_id           = "AllowCloudFrontInvokeFunctionUrl"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.demo.function_name
  principal              = "cloudfront.amazonaws.com"
  source_arn             = aws_cloudfront_distribution.demo.arn
  function_url_auth_type = "AWS_IAM"
}

resource "aws_lambda_permission" "cloudfront_invoke_function" {
  statement_id  = "AllowCloudFrontInvokeFunction"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.demo.function_name
  principal     = "cloudfront.amazonaws.com"
  source_arn    = aws_cloudfront_distribution.demo.arn
}

# --- Distribution (R78) ------------------------------------------------------
#
# Managed policies only. Nothing but /static/* is ever cached at the edge.

data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_origin_request_policy" "all_viewer_except_host_header" {
  name = "Managed-AllViewerExceptHostHeader"
}

data "aws_cloudfront_response_headers_policy" "security_headers" {
  name = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "demo" {
  enabled         = var.demo_enabled
  is_ipv6_enabled = true
  price_class     = "PriceClass_100"
  comment         = "draftsmith hosted demo (${var.name_prefix})"
  aliases         = local.aliases

  origin {
    origin_id                = "function-url"
    domain_name              = local.function_url_host
    origin_access_control_id = var.origin_access_control_id

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  # Everything that is not /static/*: never cached.
  default_cache_behavior {
    target_origin_id           = "function-url"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security_headers.id
  }

  # The page's static files: the only cacheable paths.
  ordered_cache_behavior {
    path_pattern               = "/static/*"
    target_origin_id           = "function-url"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security_headers.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The default CloudFront certificate unless a custom hostname is set; then
  # the bootstrap's certificate for that name, SNI only (R78, R90).
  viewer_certificate {
    cloudfront_default_certificate = var.custom_domain == ""
    acm_certificate_arn            = var.custom_domain == "" ? null : var.acm_certificate_arn
    ssl_support_method             = var.custom_domain == "" ? null : "sni-only"
    minimum_protocol_version       = var.custom_domain == "" ? null : "TLSv1.2_2021"
  }

  # The owner may attach a WAF or a flat-rate plan by hand (A23); the next
  # deploy must not undo it.
  lifecycle {
    ignore_changes = [web_acl_id]
  }
}
