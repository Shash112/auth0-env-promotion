# Technical implementation guide

How the Auth0 promotion pipeline works, step by step. For "how do I run it" see [HOW_TO_RUN.md](HOW_TO_RUN.md).
For the full first-time setup see [SETUP.md](SETUP.md); for day-2 operations see [RUNBOOK.md](RUNBOOK.md).

## 1. The idea in one paragraph

**Dev** is the only tenant a human edits. A job *exports* Dev into Terraform code, *transforms* it so it is
tenant-agnostic (no hard-coded IDs, secrets or URLs), and opens a pull request. After the PR is merged, the
same code is *applied* to **SIT → Pre → Prod** in order. Whatever differs per tenant (secrets, callback URLs,
domains, credentials) is read from **AWS** at run time and handed to Terraform only inside that process.
GitHub stores no secrets.

## 2. Components

| Component | Where | Role |
|---|---|---|
| Auth0 CLI (`auth0 tf generate`) | `scripts/export.sh` | Reads the Dev tenant and writes Terraform (`auth0_generated.tf` + import blocks). |
| Supplementary exporter | `scripts/export_extra.py` | Exports what the CLI cannot (Event Streams) via the Management API. |
| Transformer | `scripts/transform.py`, `config/transform.json` | Converts raw export into module code + two catalogs. |
| Shared module | `modules/tenant_config/` | The generated config (`auth0_*.tf`). Identical for every environment. |
| Root module | `main.tf`, `variables.tf`, `providers.tf`, `outputs.tf`, `backend.tf` | Wraps the module; takes domain, secrets, overrides as variables. |
| Value broker | `scripts/env_values.py` | Reads/writes per-environment values in AWS; runs a command with them injected. |
| Plan tooling | `scripts/plan_tools.py`, `config/policy.json` | Summary, plan hash, policy checks (no destroys, forbidden URLs). |
| Adopt | `scripts/adopt.py` | Writes `import` blocks for resources a fresh tenant already contains. |
| Smoke test | `scripts/smoke.py` | Checks domain, M2M credentials and Management API scopes. |
| Bootstrap | `bootstrap/` | One-time AWS infra: state bucket, lock table, KMS, secret containers, OIDC roles. |
| Workflows | `.github/workflows/` | `export`, `ci`, `deploy`, `drift`, `adopt` + reusable `_terraform`. |
| Per-env settings | `environments/<env>/` | `backend.hcl` (state key), `secrets.ignore`, `overrides.accept`, `imports.tf`. |

## 3. End-to-end flow

```mermaid
flowchart TD
  A[Dev tenant edited in dashboard] --> B[export-from-source workflow]
  B --> C[auth0 tf generate + export_extra.py]
  C --> D[transform.py]
  D --> E[PR: module code + catalogs]
  E --> F[ci: validate, tests, plan sit/pre/prod, value-gap report]
  F --> G[value owner fills AWS values]
  G --> H[merge to main]
  H --> I[deploy: sit plan/apply]
  I --> J{{approve pre}} --> K[pre plan/apply]
  K --> L{{approve prod}} --> M[prod plan/apply]
```

### Stage 1: Export (workflow `export.yml`, or `make export` locally)

Runs weekly (Monday 04:43 UTC) or on demand.

1. **Assume AWS role** `auth0-terraform-dev-export` through GitHub OIDC (no stored keys).
2. **Install the Auth0 CLI** at a pinned version; the tarball's SHA-256 is checked against the release `checksums.txt`.
3. **`env_values.py exec dev --creds-only -- ./scripts/export.sh dev`**: fetches Dev's domain and M2M
   credentials from AWS and exports them as `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `AUTH0_CLIENT_SECRET` for that one process.
4. **`export.sh`**:
   1. `auth0 login` with the M2M credentials.
   2. Deletes leftovers from earlier exports (the CLI plans over every `.tf` in its output folder, so stale files break it).
   3. `auth0 tf generate --force --output-dir exports/dev` produces `auth0_generated.tf` and `auth0_import.tf`.
      `RESOURCES="auth0_client,auth0_role"` limits the scope.
   4. Fails if `auth0_generated.tf` is empty.
   5. `export_extra.py` adds Event Streams (`auth0_extra_generated.tf`, `auth0_extra_import.tf`). A failure here only warns.
   6. `transform.py` (stage 2).
5. **Snapshot** the raw `.tf` and `.txt` files to `s3://<bucket>/exports/dev/<timestamp>-<sha>/` (audit/restore point).
6. **Validate**: `terraform fmt -check`, `terraform init -backend=false`, `terraform validate`, unit tests.
7. **Open a PR** (`peter-evans/create-pull-request`) with only `modules/tenant_config/` and `config/`. The body includes
   `transform-report.txt` (things a human must look at). Without the optional `EXPORT_PR_TOKEN` secret, GitHub does not
   run `ci` on the PR.

### Stage 2: Transform (`scripts/transform.py`)

The raw export is tied to the Dev tenant. The transform makes it promotable:

| Raw export has | Transform produces | Why |
|---|---|---|
| Literal IDs of other exported resources | Terraform references (`auth0_client.web.client_id`) | IDs differ in every tenant. |
| `x = null # sensitive` | `try(var.secrets["<addr>.<path>"], null)` | Auth0 never returns secrets; each env supplies its own. |
| Env-specific attributes listed in `config/transform.json` `env_attrs` (callbacks, logout URLs, origins, custom domain, support email, …) | `try(var.overrides["<addr>.<path>"], <Dev value>)` | Falls back to the Dev value if no override is set. |
| Dev domain inside strings | `${var.tenant_domain}` | Target tenant's own domain. |
| `auth0_client.client_id` literal | Removed | The target tenant assigns it. |
| Types in `skip_types` / names in `skip_names` | Dropped | e.g. client credentials, platform tooling objects. |

Outputs:
- `modules/tenant_config/auth0_<type>.tf`, one file per resource type (header: *GENERATED, do not edit*)
- `modules/tenant_config/auth0_outputs.tf` (name → ID maps such as `client_ids`)
- `config/secrets.catalog.json`: every secret key an environment must supply
- `config/overrides.catalog.json`: every env-specific attribute and its Dev value
- `exports/dev/transform-report.txt`: leftovers needing a human

### Stage 3: Pull request checks (`ci.yml`)

On every PR to `main`:

1. **`checks`** job: `terraform fmt -check`, `terraform validate` (no backend), unit tests, `config/*.json` parse test.
2. **`plan-sit`, `plan-pre`, `plan-prod`** (same-repo PRs only; forks get static checks only). Each calls the reusable
   workflow `_terraform.yml` in `plan` mode (see stage 4) and posts a single updating PR comment containing the value-gap
   report and a plan summary (resource names and actions; no values).

### Stage 4: Plan / apply one environment (`_terraform.yml`)

The reusable workflow used by `ci`, `deploy` and `drift`. Inputs: `environment`, `mode` (`plan`|`apply`),
`expected_hash`, `allow_destroy`.

| Step | What happens |
|---|---|
| Assume role | `auth0-terraform-<env>-plan` or `-apply` through OIDC. The apply role's trust policy only accepts jobs running in the GitHub environment `<env>`, so Pre/Prod apply requires the approval. |
| `make init ENV=<env>` | Copies `environments/<env>/imports.tf` to `env_imports.tf` (if present), then `terraform init -reconfigure -backend-config=environments/<env>/backend.hcl` → S3 state key `auth0/<env>/terraform.tfstate`, DynamoDB lock, encrypted. |
| `terraform validate` | Schema check against the real provider. |
| `env_values.py check <env>` | Compares both catalogs with what AWS holds (see §5). Writes a markdown gap report. Fails on errors. |
| Plan | `env_values.py exec <env> --creds m2m-plan -- terraform plan -detailed-exitcode -out=tfplan`. Exit 0 = no changes, 2 = changes, 1 = error. |
| Summarise, hash, policy | `plan_tools.py summary` (table), `hash` (SHA-256 of what would change), `policy` (see §6). |
| Verify hash *(apply only)* | The apply job re-plans; if its hash ≠ the hash of the reviewed plan, it aborts. |
| Apply *(apply only)* | `env_values.py exec <env> --creds m2m -- terraform apply tfplan`. |
| Record outputs | Prints the target tenant's new `client_ids` to the run summary so apps can be repointed. |

Plan files are never uploaded or stored: they embed secret values. That is why apply re-plans and compares hashes.

### Stage 5: Deploy (`deploy.yml`)

Triggered by a push to `main` touching `*.tf`, `modules/`, `environments/`, `config/`, or the deploy workflows (or manually).

```
sit-plan → (changes?) sit-apply → pre-plan → (changes?) pre-apply [APPROVAL] → prod-plan → (changes?) prod-apply [APPROVAL]
```

- A stage runs only if the previous one succeeded or had nothing to change.
- `pre` and `prod` apply jobs pause until a required reviewer approves the GitHub environment.
- `concurrency: deploy` queues deployments (never cancels a running apply).
- Manual run option `allow_destroy` lifts the no-destroy rule.

### Stage 6: Drift (`drift.yml`) and Adopt (`adopt.yml`)

- **Drift**: daily plan for sit/pre/prod on `main`. A non-empty plan means someone edited a tenant by hand (or a deploy is pending). One GitHub issue is opened/updated.
- **Adopt**: a brand-new tenant already contains a default database connection and "Default App". `adopt.py` calls the
  Management API, matches resources by exact name/identifier (clients, connections, APIs, roles, orgs, actions, log/event streams) and writes
  `environments/<env>/imports.tf` with `import` blocks. `make init` copies it into the root so Terraform adopts instead of creating (avoids 409 errors).

## 4. Where state and values live

| Item | Location |
|---|---|
| Terraform state + lock | S3 `auth0/<env>/terraform.tfstate` + DynamoDB table |
| Auth0 M2M credentials | Secrets Manager `auth0/<env>/m2m` (apply), `auth0/<env>/m2m-plan` (plan) |
| Tenant secrets | Secrets Manager `auth0/<env>/tenant-secrets` (JSON map: key → value) |
| Tenant domain | SSM `/auth0/<env>/domain` |
| Overrides | SSM `/auth0/<env>/overrides` (JSON map, max 8 KB) |
| Export snapshots | S3 `exports/dev/<timestamp>-<sha>/` (lifecycle-expired, default 1 year) |
| Encryption | One KMS key per environment; each role decrypts only its own |

## 5. How values reach Terraform (`scripts/env_values.py`)

`exec <env> [--creds m2m|m2m-plan] [--creds-only] -- <command>`:

1. Reads the domain, the chosen M2M secret, and (unless `--creds-only`) tenant-secrets and overrides from AWS.
2. Starts `<command>` with these in **its environment only**: `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `AUTH0_CLIENT_SECRET`,
   `TF_VAR_auth0_domain`, `TF_VAR_environment`, `TF_VAR_secrets`, `TF_VAR_overrides`.
3. Nothing is written to disk.

Other commands: `check`, `show` (never prints secret values), `put-secret`, `put-override`, `rm-secret`, `rm-override`, `put-m2m`, `set-domain`.

**Value-gap check (`check`)** compares `config/secrets.catalog.json` and `config/overrides.catalog.json` with AWS:

| Finding | sit | pre / prod |
|---|---|---|
| Secret missing | warning | **error** (unless in `environments/<env>/secrets.ignore`) |
| Override not set | warning | **error** (unless in `overrides.accept`, meaning "same as Dev is intentional") |
| Key in AWS not used by config (stale/typo) | error | error |

## 6. Guardrails (`config/policy.json` + `plan_tools.py policy`)

- `block_destroy_envs` (sit, pre, prod): any delete in the plan fails unless `allow_destroy` was set on a manual deploy.
- `forbidden_patterns` (pre, prod): the plan fails if any value contains `localhost`, `127.0.0.1`, `.ngrok`, `http://0.0.0.0`
  (add the Dev tenant domain here).
- `strict_envs` (pre, prod): value gaps are errors rather than warnings.
- Plan hash must match between the reviewed plan and the apply plan.
- Separate plan and apply roles; actions pinned by commit SHA; provider versions locked in `.terraform.lock.hcl`.

## 7. AWS bootstrap (`bootstrap/`, run once by an admin)

| Resource | Purpose |
|---|---|
| S3 bucket (versioned, encrypted, private) + DynamoDB table | Terraform state and locks |
| KMS key + alias per environment | Encrypts that environment's values |
| Secrets Manager secrets, SSM parameters | Empty containers for M2M creds, tenant secrets, domain, overrides |
| S3 lifecycle rule | Expires export snapshots |
| IAM OIDC provider for GitHub | Keyless authentication |
| IAM roles `auth0-terraform-<env>-plan` / `-apply`, `auth0-terraform-dev-export` | Least-privilege, per-environment |
| IAM operator policy | Attach to people who populate values |

`scripts/gh_setup.sh` then creates GitHub environments `sit`, `pre`, `prod` (required reviewers on pre/prod, `main` only) and the
repo variables `AWS_ACCOUNT_ID`, `AWS_REGION`.

## 8. Makefile targets

| Target | Does |
|---|---|
| `make tools` / `make doctor` | Install missing tools to `~/.local/bin`; check the machine is ready (`ARGS=--aws` also checks AWS). |
| `make validate` / `fmt` / `lint` / `test` | Offline checks and unit tests. |
| `make smoke ENV=x` | Domain + credentials + Management API scope probe. |
| `make export` | Export Dev and regenerate module + catalogs. |
| `make init ENV=x` | Init with that environment's state backend. |
| `make check ENV=x` / `show ENV=x` | Value-gap check / list what AWS holds. |
| `make plan ENV=x` | init + check + plan + policy. |
| `make apply ENV=x` | Applies the `tfplan` from `make plan` (normally pipeline-only). |
| `make adopt ENV=x` | Write `environments/x/imports.tf`. |

## 9. What is and is not cloned

- **Cloned**: apps, APIs and scopes, connections, actions and trigger bindings, forms, event/log streams, phone and email providers,
  email templates, prompts and custom text, branding, pages, MFA, attack protection, tenant settings (everything in `auth0 tf generate --help` plus Event Streams).
- **Never stored or copied**: users and passwords, tenant signing keys, client secrets (each tenant generates its own).
- **Not exported**: legacy rules/hooks. Add hand-written `.tf` files (not named `auth0_*.tf`) to `modules/tenant_config/`.
- Connection-to-app links are non-authoritative: an app Dev keeps *disabled* on a connection is not enforced in the target.
- Tenant entitlements differ; unsupported settings fail with 403 at apply. Add drop rules in `config/transform.json`.
- Terraform state contains secret values; keep the state bucket access narrow.

## 10. Tests

`python3 -m unittest discover -s tests` (or `make test`) runs offline tests for the transform, adopt and plan tools
(`tests/test_tools.py`, fixtures in `tests/fixtures/`). CI runs them on every PR and in the export job.
