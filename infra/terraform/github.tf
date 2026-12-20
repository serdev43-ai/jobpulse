data "github_repository" "repo" {
  name = var.github_repository
}

# Connection string for the owner-run `make demo-publish` refresh workflow (owner role:
# it loads the snapshot). Created only when Terraform also manages the Neon project.
resource "github_actions_secret" "demo_database_url" {
  count = var.enable_neon ? 1 : 0

  repository  = data.github_repository.repo.name
  secret_name = "DEMO_DATABASE_URL" # pragma: allowlist secret (name only)
  value       = neon_project.demo[0].connection_uri
}

resource "github_actions_secret" "gemini_api_key" {
  count = var.gemini_api_key == "" ? 0 : 1

  repository  = data.github_repository.repo.name
  secret_name = "GEMINI_API_KEY" # pragma: allowlist secret (name only)
  value       = var.gemini_api_key
}

resource "github_actions_variable" "demo_mode" {
  repository    = data.github_repository.repo.name
  variable_name = "DEMO_DATA_SOURCE"
  value         = "committed-snapshot" # Pages builds from frontend/public/demo, never from sources
}

# Branch protection is free on public repositories.
resource "github_branch_protection" "main" {
  repository_id           = data.github_repository.repo.node_id
  pattern                 = "main"
  required_linear_history = true
  allows_force_pushes     = false
  allows_deletions        = false

  required_status_checks {
    strict   = true
    contexts = var.required_checks
  }
}
