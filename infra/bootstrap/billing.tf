# The demo's budget (R85), and the retired cost-tag activation (R91, S52).
#
# The budget sees only charges AWS attributes to resources carrying the tag,
# and only after the tag key has been activated in Billing; until then it
# reports nothing and cannot alarm. It is a detector, not a limit. The owner's
# account-wide budget, which this root does not manage, is the control that
# sees everything.

resource "aws_budgets_budget" "demo" {
  name         = var.name_prefix
  budget_type  = "COST"
  limit_amount = tostring(var.demo_budget_amount)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = [local.cost_tag_filter]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}

# Cost-allocation-tag activation is an account-wide Billing setting that
# other cost reports may rely on, so Terraform never creates, changes or
# destroys it (R81, R91; S52). The owner activates the project key by hand,
# with the CLI, as R88's procedure says. The provider offers no read-only data
# source for a tag's activation status (checked at v6.75.0), so the bootstrap
# does not check it either; R88's `aws ce list-cost-allocation-tags` step is
# the check.
#
# The increment-7 bootstrap declared aws_ce_cost_allocation_tag.project, and
# destroying that resource sets the key Inactive for the whole account. This
# block makes Terraform forget it instead, on any state that holds it. It
# stays permanently.
removed {
  from = aws_ce_cost_allocation_tag.project

  lifecycle {
    destroy = false
  }
}
