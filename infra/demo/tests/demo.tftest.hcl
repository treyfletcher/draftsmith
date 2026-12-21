# R80 (a): the demo root's resolved values, with a mocked provider and no
# credentials. Every run applies against the mock, so computed values (the
# distribution's ARN, the Function URL) are known when the assertions read
# them. The CI `infra` job counts the run blocks in this directory and fails
# unless at least that many runs pass: keep every `run` at column 0.

mock_provider "aws" {}

variables {
  package_path             = "tests/fixtures/package.zip"
  execution_role_arn       = "arn:aws:iam::123456789012:role/draftsmith-demo-exec"
  origin_access_control_id = "E2OACEXAMPLE01"
}

# The managed policies. A mocked provider fills in *computed* attributes only,
# and an override can set nothing else. In hashicorp/aws 6.75.0 the `id` of the
# cache-policy and origin-request-policy data sources is an optional argument,
# not a computed attribute, so under the mock it is null whatever an override
# says: those lookups cannot be told apart by value here, and a behaviour's
# cache_policy_id and origin_request_policy_id are null in every run. The run
# "managed_policy_lookups_r78" asserts the lookups' names and pins that premise,
# so the day the mock does supply an id that run fails and says what to restore.
# Which lookup each behaviour uses is checked by reference in tests/ (spec
# flag S44). The response-headers lookup's id is computed: it is overridden
# with the real id and asserted on both behaviours.
override_data {
  target = data.aws_cloudfront_response_headers_policy.security_headers
  values = {
    id = "67f7725c-6f97-4210-82d7-5512b31e9d03"
  }
}

override_resource {
  target = aws_lambda_function_url.demo
  values = {
    function_url = "https://abcdefghijklmnopqrstuvwxyz012345.lambda-url.us-east-1.on.aws/"
  }
}

override_resource {
  target = aws_cloudfront_distribution.demo
  values = {
    arn         = "arn:aws:cloudfront::123456789012:distribution/EMOCKDIST0001"
    domain_name = "dmock0001.cloudfront.net"
    id          = "EMOCKDIST0001"
  }
}

run "function_r76" {
  command = apply

  assert {
    condition     = aws_lambda_function.demo.function_name == "draftsmith-demo"
    error_message = "R76: the function is named for name_prefix."
  }

  assert {
    condition     = aws_lambda_function.demo.runtime == "python3.12"
    error_message = "R76: runtime python3.12."
  }

  assert {
    condition     = tolist(aws_lambda_function.demo.architectures) == tolist(["x86_64"])
    error_message = "R76: x86_64 only."
  }

  assert {
    condition     = aws_lambda_function.demo.handler == "lambda_handler.handler"
    error_message = "R76: the handler is lambda_handler.handler."
  }

  assert {
    condition     = aws_lambda_function.demo.memory_size == 512
    error_message = "R76: memory is 512 MB."
  }

  assert {
    condition     = aws_lambda_function.demo.timeout == 10
    error_message = "R76: timeout is 10 seconds."
  }

  assert {
    condition     = aws_lambda_function.demo.reserved_concurrent_executions == 5
    error_message = "R79: reserved concurrency defaults to 5 while the demo is enabled."
  }

  assert {
    condition     = aws_lambda_function.demo.role == "arn:aws:iam::123456789012:role/draftsmith-demo-exec"
    error_message = "R76: the function runs as the bootstrap's execution role."
  }

  assert {
    condition     = keys(one(aws_lambda_function.demo.environment).variables) == tolist(["DRAFTSMITH_SESSIONS_TABLE"])
    error_message = "R76: the environment has exactly one key."
  }

  assert {
    condition     = one(aws_lambda_function.demo.environment).variables["DRAFTSMITH_SESSIONS_TABLE"] == "draftsmith-demo-sessions"
    error_message = "R76: the one key names the session table."
  }

  assert {
    condition     = one(aws_lambda_function.demo.logging_config).log_format == "JSON"
    error_message = "R76: JSON logs."
  }

  assert {
    condition     = one(aws_lambda_function.demo.logging_config).log_group == "/aws/lambda/draftsmith-demo"
    error_message = "R76: logs go to the managed log group."
  }

  assert {
    condition     = aws_cloudwatch_log_group.function.retention_in_days == 14
    error_message = "R76: logs are kept 14 days by default."
  }
}

run "table_r75" {
  command = apply

  assert {
    condition     = aws_dynamodb_table.sessions.name == "draftsmith-demo-sessions"
    error_message = "R75: the table is named for name_prefix."
  }

  assert {
    condition     = aws_dynamodb_table.sessions.hash_key == "session_id"
    error_message = "R75: the partition key is session_id."
  }

  assert {
    condition     = aws_dynamodb_table.sessions.billing_mode == "PAY_PER_REQUEST"
    error_message = "R75: on-demand billing."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.on_demand_throughput).max_read_request_units == 50
    error_message = "R75: reads are capped at 50 request units by default."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.on_demand_throughput).max_write_request_units == 25
    error_message = "R75: writes are capped at 25 request units by default."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.ttl).attribute_name == "expires_at"
    error_message = "R75: the TTL attribute is expires_at."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.ttl).enabled == true
    error_message = "R75: TTL is enabled."
  }
}

run "only_through_cloudfront_r77" {
  command = apply

  assert {
    condition     = aws_lambda_function_url.demo.authorization_type == "AWS_IAM"
    error_message = "R77: the Function URL requires IAM authorization."
  }

  assert {
    condition     = aws_lambda_function_url.demo.invoke_mode == "BUFFERED"
    error_message = "R77: buffered invoke mode."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_url.action == "lambda:InvokeFunctionUrl"
    error_message = "R77: the first permission is InvokeFunctionUrl."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_url.principal == "cloudfront.amazonaws.com"
    error_message = "R77: InvokeFunctionUrl is for CloudFront only."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_url.source_arn == "arn:aws:cloudfront::123456789012:distribution/EMOCKDIST0001"
    error_message = "R77: InvokeFunctionUrl is for this distribution only."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_url.function_url_auth_type == "AWS_IAM"
    error_message = "R77: InvokeFunctionUrl applies to the IAM-authorized URL."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_function.action == "lambda:InvokeFunction"
    error_message = "R77: the second permission is InvokeFunction."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_function.principal == "cloudfront.amazonaws.com"
    error_message = "R77: InvokeFunction is for CloudFront only."
  }

  assert {
    condition     = aws_lambda_permission.cloudfront_invoke_function.source_arn == "arn:aws:cloudfront::123456789012:distribution/EMOCKDIST0001"
    error_message = "R77: InvokeFunction is for this distribution only."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.origin).origin_access_control_id == "E2OACEXAMPLE01"
    error_message = "R77: the origin signs with the bootstrap's origin access control."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.origin).domain_name == "abcdefghijklmnopqrstuvwxyz012345.lambda-url.us-east-1.on.aws"
    error_message = "R78: the one origin is the Function URL's host."
  }
}

run "managed_policy_lookups_r78" {
  command = apply

  assert {
    condition     = data.aws_cloudfront_cache_policy.caching_disabled.name == "Managed-CachingDisabled"
    error_message = "R78: the default behaviour's cache policy is looked up as Managed-CachingDisabled."
  }

  assert {
    condition     = data.aws_cloudfront_cache_policy.caching_optimized.name == "Managed-CachingOptimized"
    error_message = "R78: the /static/* cache policy is looked up as Managed-CachingOptimized."
  }

  assert {
    condition     = data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.name == "Managed-AllViewerExceptHostHeader"
    error_message = "R78: the origin request policy is looked up as Managed-AllViewerExceptHostHeader."
  }

  assert {
    condition     = data.aws_cloudfront_response_headers_policy.security_headers.name == "Managed-SecurityHeadersPolicy"
    error_message = "R78: the response headers policy is looked up as Managed-SecurityHeadersPolicy."
  }

  assert {
    condition     = data.aws_cloudfront_cache_policy.caching_disabled.id == null && data.aws_cloudfront_cache_policy.caching_optimized.id == null && data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.id == null
    error_message = "The mocked provider now gives these lookups an id. Override each with its real id and assert every behaviour's cache_policy_id and origin_request_policy_id by value again (spec flag S44)."
  }
}

run "distribution_r78" {
  command = apply

  assert {
    condition     = toset(one(aws_cloudfront_distribution.demo.default_cache_behavior).allowed_methods) == toset(["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"])
    error_message = "R78: the default behaviour allows all seven methods."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.default_cache_behavior).viewer_protocol_policy == "redirect-to-https"
    error_message = "R78: the default behaviour redirects HTTP to HTTPS."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.default_cache_behavior).response_headers_policy_id == "67f7725c-6f97-4210-82d7-5512b31e9d03"
    error_message = "R78: the default behaviour uses Managed-SecurityHeadersPolicy."
  }

  assert {
    condition     = length(aws_cloudfront_distribution.demo.ordered_cache_behavior) == 1
    error_message = "R78: exactly one ordered behaviour."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.ordered_cache_behavior).path_pattern == "/static/*"
    error_message = "R78: the ordered behaviour is /static/*."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.ordered_cache_behavior).response_headers_policy_id == "67f7725c-6f97-4210-82d7-5512b31e9d03"
    error_message = "R78: /static/* uses Managed-SecurityHeadersPolicy."
  }

  assert {
    condition     = toset(one(aws_cloudfront_distribution.demo.ordered_cache_behavior).allowed_methods) == toset(["GET", "HEAD"])
    error_message = "R78: /static/* allows GET and HEAD only."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.ordered_cache_behavior).viewer_protocol_policy == "redirect-to-https"
    error_message = "R78: /static/* redirects HTTP to HTTPS."
  }

  assert {
    condition     = aws_cloudfront_distribution.demo.price_class == "PriceClass_100"
    error_message = "R78: price class 100."
  }

  assert {
    condition     = aws_cloudfront_distribution.demo.enabled == true
    error_message = "R78: the distribution is enabled while the demo is."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.viewer_certificate).cloudfront_default_certificate == true
    error_message = "R78: the default certificate without a custom domain."
  }

  assert {
    condition     = try(length(aws_cloudfront_distribution.demo.aliases), 0) == 0
    error_message = "R78: no alias without a custom domain."
  }

  assert {
    condition     = output.demo_url == "https://dmock0001.cloudfront.net/"
    error_message = "R74: without a custom domain the demo is served on its CloudFront domain."
  }
}

run "custom_domain_r78" {
  command = apply

  variables {
    custom_domain       = "draftsmith.example.com"
    acm_certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"
  }

  assert {
    condition     = aws_cloudfront_distribution.demo.aliases == toset(["draftsmith.example.com"])
    error_message = "R78: the one alias is custom_domain."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.viewer_certificate).acm_certificate_arn == "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"
    error_message = "R78: the bootstrap's certificate for that name."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.viewer_certificate).ssl_support_method == "sni-only"
    error_message = "R78: SNI only."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.viewer_certificate).minimum_protocol_version == "TLSv1.2_2021"
    error_message = "R78: minimum protocol TLSv1.2_2021."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.demo.viewer_certificate).cloudfront_default_certificate == false
    error_message = "R78: not the default certificate when a domain is set."
  }

  assert {
    condition     = output.demo_url == "https://draftsmith.example.com/"
    error_message = "R74: with a custom domain the demo URL is that name."
  }
}

run "kill_switch_r79" {
  command = apply

  variables {
    demo_enabled = false
  }

  assert {
    condition     = aws_lambda_function.demo.reserved_concurrent_executions == 0
    error_message = "R79: demo_enabled = false sets reserved concurrency to 0."
  }

  assert {
    condition     = aws_cloudfront_distribution.demo.enabled == false
    error_message = "R79: demo_enabled = false disables the distribution."
  }
}

run "ceilings_follow_their_variables_r79" {
  command = apply

  variables {
    reserved_concurrency    = 10
    max_read_request_units  = 100
    max_write_request_units = 1
  }

  assert {
    condition     = aws_lambda_function.demo.reserved_concurrent_executions == 10
    error_message = "R79: reserved concurrency follows its variable up to 10."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.on_demand_throughput).max_read_request_units == 100
    error_message = "R79: the read ceiling follows its variable up to 100."
  }

  assert {
    condition     = one(aws_dynamodb_table.sessions.on_demand_throughput).max_write_request_units == 1
    error_message = "R79: the write ceiling follows its variable down to 1."
  }
}
