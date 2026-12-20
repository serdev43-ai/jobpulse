variable "github_owner" {
  description = "GitHub user or organisation that owns the repository."
  type        = string
}

variable "github_repository" {
  description = "Repository name, e.g. jobpulse."
  type        = string
  default     = "jobpulse"
}

variable "enable_neon" {
  description = "Create the Neon demo database (needs NEON_API_KEY). Off: GitHub part only."
  type        = bool
  default     = false
}

variable "neon_region" {
  description = "Neon region; Frankfurt is closest to the data's audience."
  type        = string
  default     = "aws-eu-central-1"
}

variable "demo_reader_role" {
  description = "Read-only role the public demo API would use."
  type        = string
  default     = "jobpulse_api"
}

variable "gemini_api_key" {
  description = "Optional Gemini key for a hosted demo API (free tier). Empty: secret not created."
  type        = string
  default     = ""
  sensitive   = true
}

variable "required_checks" {
  description = "CI job names that must pass before merging into main."
  type        = list(string)
  default     = ["Lint + types", "Unit tests", "Frontend (types, lint, tests, build)"]
}
