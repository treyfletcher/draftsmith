# Names frozen at the end of increment 7: the deploy workflow's environment
# variables and the demo root's inputs come from these.

output "deploy_role_arn" {
  description = "The role the deploy workflow assumes through OIDC."
  value       = aws_iam_role.deploy.arn
}

output "execution_role_arn" {
  description = "The function's role: the demo root's execution_role_arn input."
  value       = aws_iam_role.execution.arn
}

output "state_bucket" {
  description = "The demo root's state bucket, for its init-time backend configuration."
  value       = aws_s3_bucket.state.bucket
}

output "origin_access_control_id" {
  description = "The demo root's origin_access_control_id input."
  value       = aws_cloudfront_origin_access_control.function.id
}

output "acm_certificate_arn" {
  description = "The issued certificate for custom_domain (the demo root's acm_certificate_arn input), or empty without a custom hostname."
  value       = local.custom_hostname ? aws_acm_certificate_validation.demo[0].certificate_arn : ""
}
