# The demo root (R74): applied only by the deploy workflow, through the deploy
# role the bootstrap created. It holds the demo's seven resources and nothing
# that grants a permission, issues a certificate or changes DNS: the IAM roles,
# the origin access control, the certificate and the records are the
# bootstrap's (R81, R90).
#
# The S3 backend is completed at `terraform init` time, never committed:
#
#   terraform init \
#     -backend-config="bucket=<the bootstrap's state_bucket output>" \
#     -backend-config="key=demo/terraform.tfstate" \
#     -backend-config="region=us-east-1" \
#     -backend-config="use_lockfile=true" \
#     -backend-config="encrypt=true"
#
# CI validates this root with `init -backend=false`, so no bucket and no
# credentials are needed there.

terraform {
  required_version = ">= 1.11, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  backend "s3" {}
}

# Every taggable resource carries the R91 cost allocation tag. The deploy
# role is confined to the distribution by the same tag (R92), so it must be
# present when the distribution is created.
provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      project = var.name_prefix
    }
  }
}
