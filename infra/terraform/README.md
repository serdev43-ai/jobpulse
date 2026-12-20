# Terraform: GitHub settings and the Neon demo database

Status: `terraform fmt`, `init` and `validate` pass locally and in CI
(`.github/workflows/terraform.yml`). **Not applied yet**: it needs the owner's GitHub token and
Neon API key (TBD).

| File | Manages |
|---|---|
| `github.tf` | Actions secrets `DEMO_DATABASE_URL`, optional `GEMINI_API_KEY`, variable `DEMO_DATA_SOURCE`, branch protection on `main` with the CI checks required |
| `neon.tf` | Neon project `jobpulse-demo` (Postgres 16, Frankfurt, free-plan 6 h history), read-only role `jobpulse_api`; off unless `enable_neon = true` |
| `outputs.tf` | connection string and reader password (sensitive), host |

Providers: `integrations/github` ~> 6.13 (partner) and `kislerdm/neon` ~> 0.18, the community
provider for Neon (checked 2026-12-20; a `neondatabase/neon` provider exists only as a 0.19
beta). Versions are pinned in `.terraform.lock.hcl` for macOS arm64 and Linux amd64.

## Apply (owner)

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set github_owner, enable_neon = true
export GITHUB_TOKEN=...   # fine-grained: Administration, Secrets, Variables (read/write) on the repo
export NEON_API_KEY=...   # Neon → Account settings → API keys (free plan, no card)
terraform init
terraform plan
terraform apply
```

Then enable `pgvector` once and load the snapshot:

```bash
export DEMO_DATABASE_URL="$(terraform output -raw neon_connection_uri)"
make demo-publish
```

## State

Local state (`terraform.tfstate`, gitignored). It holds the connection string, so keep it on
the owner's machine. A team would use a remote backend with locking (S3 + DynamoDB, GCS or
Terraform Cloud); with one maintainer and a $0 budget, local state is the honest choice.

CI never applies. `plan` runs only when the `TF_GITHUB_TOKEN` and `NEON_API_KEY` repository
secrets exist; otherwise the step prints a notice and passes.
