# The bootstrap root (R81): applied by the owner, by hand, with their own
# administrator credentials — once before the first deploy, once after it with
# `distribution_id` (R90, R92), and again only if the distribution is ever
# replaced. CI validates it and never applies it. Its state stays with the
# owner and is never committed (.gitignore).
#
# Everything that grants a permission, issues a certificate or changes DNS is
# here, so the deploy pipeline needs none of those powers.

terraform {
  required_version = ">= 1.11, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

# Every taggable resource carries the R91 cost allocation tag, with the same
# key and value as the demo root's.
provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      project = var.name_prefix
    }
  }
}

# CloudFront takes certificates from us-east-1 only (R90, A24).
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = {
      project = var.name_prefix
    }
  }
}
