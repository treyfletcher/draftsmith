# The demo's budget (R85) and the activation of its cost allocation tag (R91).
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

# At the second application only: by then the tag has been on the demo's
# resources since the first deploy, which Billing needs before the key can
# be activated. If Billing does not know the key yet, this fails and the
# apply stops; re-apply later (R91).
resource "aws_ce_cost_allocation_tag" "project" {
  count = local.pinned ? 1 : 0

  tag_key = local.cost_tag_key
  status  = "Active"
}
