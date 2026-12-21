# Account facts and the values every other file derives from.

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  # Set only at the second application (R90, R92).
  custom_hostname = var.custom_domain != ""
  pinned          = var.distribution_id != ""

  # The R91 cost allocation tag: provider default tags put it on every
  # taggable resource, the budget filters by it, and the deploy policy and
  # the distribution lookup recognise the demo's distribution by it.
  cost_tag_key    = "project"
  cost_tag_filter = join("$", ["user:${local.cost_tag_key}", var.name_prefix])

  # Distinct per account, so the name cannot collide with a bucket elsewhere.
  state_bucket = "${var.name_prefix}-tfstate-${local.account_id}"
}
