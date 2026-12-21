variable "aws_region" {
  description = "Region of the function, the table and the log group."
  type        = string
  default     = "us-east-1"
  nullable    = false
}

variable "name_prefix" {
  description = "Prefix of every resource name, and the value of the project cost tag (R91). Must equal the bootstrap's."
  type        = string
  default     = "draftsmith-demo"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,30}$", var.name_prefix))
    error_message = "name_prefix must match ^[a-z][a-z0-9-]{2,30}$."
  }
}

variable "package_path" {
  description = "Path of the verified deployment archive (dist/draftsmith-lambda.zip, R71, R72)."
  type        = string
  nullable    = false
}

variable "execution_role_arn" {
  description = "ARN of the execution role the bootstrap created (its execution_role_arn output)."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}$", var.execution_role_arn))
    error_message = "execution_role_arn must be an IAM role ARN."
  }
}

variable "origin_access_control_id" {
  description = "Id of the origin access control the bootstrap created (its origin_access_control_id output)."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[A-Z0-9]{1,64}$", var.origin_access_control_id))
    error_message = "origin_access_control_id must be the bootstrap's origin_access_control_id output, a CloudFront identifier."
  }
}

variable "reserved_concurrency" {
  description = "Most concurrent executions of the function while the demo is enabled (R79)."
  type        = number
  default     = 5
  nullable    = false

  validation {
    condition     = var.reserved_concurrency == floor(var.reserved_concurrency) && var.reserved_concurrency >= 1 && var.reserved_concurrency <= 10
    error_message = "reserved_concurrency must be a whole number from 1 to 10."
  }
}

variable "max_read_request_units" {
  description = "Most read request units per second the table serves (R79)."
  type        = number
  default     = 50
  nullable    = false

  validation {
    condition     = var.max_read_request_units == floor(var.max_read_request_units) && var.max_read_request_units >= 1 && var.max_read_request_units <= 100
    error_message = "max_read_request_units must be a whole number from 1 to 100."
  }
}

variable "max_write_request_units" {
  description = "Most write request units per second the table serves (R79)."
  type        = number
  default     = 25
  nullable    = false

  validation {
    condition     = var.max_write_request_units == floor(var.max_write_request_units) && var.max_write_request_units >= 1 && var.max_write_request_units <= 100
    error_message = "max_write_request_units must be a whole number from 1 to 100."
  }
}

variable "log_retention_days" {
  description = "How long the function's log group keeps records."
  type        = number
  default     = 14
  nullable    = false

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30], var.log_retention_days)
    error_message = "log_retention_days must be one of 1, 3, 5, 7, 14 or 30."
  }
}

variable "custom_domain" {
  description = "The demo's own hostname, or empty to serve it on the CloudFront domain only. Set together with acm_certificate_arn."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = (var.custom_domain == "") == (var.acm_certificate_arn == "")
    error_message = "custom_domain and acm_certificate_arn must be set together, or both left empty."
  }
}

variable "acm_certificate_arn" {
  description = "ARN of the certificate the bootstrap issued for custom_domain (its acm_certificate_arn output), or empty."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = var.acm_certificate_arn == "" || can(regex("^arn:aws[a-z-]*:acm:us-east-1:[0-9]{12}:certificate/[A-Za-z0-9-]+$", var.acm_certificate_arn))
    error_message = "acm_certificate_arn must be empty or an ACM certificate ARN in us-east-1."
  }
}

variable "demo_enabled" {
  description = "The kill switch (R79): false sets reserved concurrency to 0 and disables the distribution."
  type        = bool
  default     = true
  nullable    = false
}
