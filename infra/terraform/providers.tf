# Credentials come only from the environment, never from tfvars or state inputs:
#   GITHUB_TOKEN  fine-grained token: Administration + Secrets + Variables (read/write) on the repo
#   NEON_API_KEY  Neon personal API key (free plan, no card)
provider "github" {
  owner = var.github_owner
}

provider "neon" {}
