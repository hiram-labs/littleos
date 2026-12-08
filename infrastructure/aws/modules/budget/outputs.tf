output "budget_name" {
  value = var.budget_usd != null ? aws_budgets_budget.monthly[0].name : null
}
