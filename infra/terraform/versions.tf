terraform {
  required_version = ">= 1.9"

  required_providers {
    github = {
      source  = "integrations/github"
      version = "~> 6.13"
    }
    neon = {
      source  = "kislerdm/neon"
      version = "~> 0.18"
    }
  }

  # Local state, gitignored. A team would use a remote backend with locking (S3 + DynamoDB,
  # GCS, Terraform Cloud); at $0 and one maintainer, local state is the honest choice.
}
