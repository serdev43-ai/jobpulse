# Demo database on Neon's Free plan (1 GB storage per project, 100 CU-hours/month, scale to
# zero after 5 min, no card; neon.com/pricing as of 2026-12-14).
# Only the analytics marts and snippet-level core tables are loaded (make demo-publish).
resource "neon_project" "demo" {
  count = var.enable_neon ? 1 : 0

  name       = "jobpulse-demo"
  region_id  = var.neon_region
  pg_version = 16

  # Free plan limit for point-in-time restore history is 6 hours (in seconds).
  history_retention_seconds = 21600

  branch {
    name          = "main"
    database_name = "jobpulse"
    role_name     = "jobpulse_owner"
  }
}

resource "neon_role" "reader" {
  count = var.enable_neon ? 1 : 0

  project_id = neon_project.demo[0].id
  branch_id  = neon_project.demo[0].default_branch_id
  name       = var.demo_reader_role
}
