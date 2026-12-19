# Names frozen at the end of increment 7 for the deploy workflow and the smoke
# check (increment 8).

output "demo_url" {
  description = "The demo's public URL: the custom hostname when one is set, else the CloudFront domain."
  value       = var.custom_domain == "" ? "https://${aws_cloudfront_distribution.demo.domain_name}/" : "https://${var.custom_domain}/"
}

output "distribution_id" {
  description = "The distribution's id, for invalidations and for the bootstrap's second application (R90, R92)."
  value       = aws_cloudfront_distribution.demo.id
}

output "distribution_arn" {
  description = "The distribution's ARN."
  value       = aws_cloudfront_distribution.demo.arn
}

output "distribution_domain_name" {
  description = "The distribution's own domain name, which the smoke check always uses (A31)."
  value       = aws_cloudfront_distribution.demo.domain_name
}

output "function_name" {
  description = "The function's name."
  value       = aws_lambda_function.demo.function_name
}

output "function_url" {
  description = "The Function URL, which refuses unsigned requests (R77, R87 L3)."
  value       = aws_lambda_function_url.demo.function_url
}

output "table_name" {
  description = "The session table's name."
  value       = aws_dynamodb_table.sessions.name
}

output "log_group_name" {
  description = "The function's log group."
  value       = aws_cloudwatch_log_group.function.name
}
