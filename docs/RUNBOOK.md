# Runbook

All values live in AWS and are managed with `scripts/env_values.py` (needs AWS access to the environment;
the `operator_policy_arn` from `bootstrap/` grants it). Secret values are never printed or put on a command line.

## A new export added secrets or overrides (the normal case)

1. Open the export PR. The CI comments `Value gaps for sit|pre|prod` list exactly what is missing.
2. Set them per environment:
   ```sh
   python3 scripts/env_values.py put-secret   <env> <secret key>                  # hidden prompt
   python3 scripts/env_values.py put-override <env> <override key> '<json value>'
   ```
   Keys come from `config/secrets.catalog.json` and `config/overrides.catalog.json` (which also shows the Dev value).
3. If a value should simply stay the same as Dev, add its key to `environments/<env>/overrides.accept`
   (or, for an unused secret, `environments/<env>/secrets.ignore`) in the PR, so a reviewer sees the decision.
4. Re-run the PR's CI (push or re-run jobs). Gap comments disappear when everything is set. Merge.

## Rotate a secret

`put-secret <env> <key>` with the new value, then run `deploy` (workflow_dispatch). Terraform sees the new value and updates
the tenant. Rotating an Auth0 M2M app: `put-m2m <env>` (and `put-m2m <env> --creds m2m-plan`).

## Inspect what an environment has

`python3 scripts/env_values.py show <env>`: domain, override keys with values, secret **names** only.
`... check <env>`: the same gap report CI produces.

## Add an environment (e.g. `uat` between sit and pre)

1. Copy `environments/sit` to `environments/uat`; change the state `key` in `backend.hcl`.
2. `terraform apply` in `bootstrap/` with `-var 'target_environments=["sit","uat","pre","prod"]'` (adds roles, keys, secrets, parameters).
3. Seed credentials (`set-domain`, `put-m2m`, `put-m2m --creds m2m-plan`).
4. In `deploy.yml` copy the sit plan/apply pair as `uat-*`, chain `needs`, and re-point `pre-plan` at `uat-*`. Add a `plan-uat` job to `ci.yml`
   and `uat` to `drift.yml`. Add `uat` to `config/policy.json` (and to the GitHub environments with reviewers if it needs approval).
5. Run `adopt-existing-resources` for `uat`.

## Roll back

`git revert <merge commit>` → PR → merge. The pipeline re-applies the previous configuration through sit, pre (approval) and prod (approval).
Rolling back a *destroy* recreates the resource with a **new ID** (tenant-generated), so apps must be repointed.

## Urgent prod fix

Preferred: fix in Dev, run `export-from-source`, merge (all gates still apply). If Prod cannot wait: a PR that changes a value in AWS
(`put-override`) plus a manual `deploy` run, or edit a generated file in a PR; **also** make the same change in Dev, otherwise the next export reverts it.
Never change Prod in the Auth0 dashboard; the drift check will flag it.

## Deletions

Policy blocks destroys in sit/pre/prod. If a delete is intended (resource removed in Dev), start `deploy` manually (`workflow_dispatch`)
with `allow_destroy` checked, and read the plan first.

## A deploy is stuck waiting

Pre and Prod wait for reviewers on the GitHub environment. Reviewers are shown the plan summary in the run. After approval the job
re-plans and only applies if the plan hash is unchanged; if the tenant changed while waiting it fails safely, so re-run the workflow.

## Drift issue opened

The plan on `main` is non-empty. Open the linked run's summary. If someone edited the tenant by hand, revert it or fold it into Dev and
re-export; if a deployment is pending, wait. The workflow comments daily while drift exists; close the issue manually once tenants match.

## Value-gap check fails in the pipeline

- *secrets missing / overrides not set* (pre, prod): set the values (above) or acknowledge in `secrets.ignore` / `overrides.accept`.
- *keys in AWS that the config no longer uses*: a typo, or the export removed that setting. Remove the stale key (`put-*` only adds;
  to delete a key, update the parameter/secret in AWS directly with the operator permissions).

## Plan shows a resource already exists (409)

The target tenant already has it. Run `adopt-existing-resources` for that environment; for names that match more than one resource, add an
`import` block manually to `environments/<env>/imports.tf`.

## Apply failed halfway

Terraform state records what was applied. Fix the cause (usually a missing secret or provider validation) and re-run; it re-plans and continues.
Do not `terraform state rm` unless you know why.

## Export fails validation

The Auth0 CLI pins its own provider version while this repo pins another; newer attributes can fail `terraform validate`. Bump the provider
constraint in `versions.tf` and `modules/tenant_config/versions.tf`, or exclude a resource type via `skip_types` in `config/transform.json`.
To make more attributes environment-specific, add them to `env_attrs` in `config/transform.json` and re-export.

## Recover an earlier export

Snapshots are in S3 under `exports/dev/<timestamp>-<sha>/` (kept 365 days by default; `export_retention_days` in `bootstrap/`).
Git history of `modules/tenant_config/` is the primary record; the snapshots are the raw audit copy.

## Upgrade the Auth0 provider or Terraform

Dependabot opens PRs. In the PR: `terraform init -upgrade`, commit the refreshed `.terraform.lock.hcl`
(`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64 -platform=darwin_amd64`), and read the sit/pre/prod plans.
Keep `TF_VERSION` in `_terraform.yml` and `terraform_version` in `ci.yml`/`export.yml` in sync.

## Sandbox end-to-end checklist (first adoption)

1. Bootstrap AWS; `gh_setup.sh`; seed `set-domain` / `put-m2m` for all four environments.
2. Run `export-from-source`; confirm the PR, the S3 snapshot and the catalogs.
3. Set values for sit; open the PR; confirm the plan comment and that gaps clear.
4. Merge; confirm SIT applies, Pre waits for approval, Prod waits after Pre.
5. Change a value in the Dev tenant, re-export, and watch it promote. Edit SIT by hand and confirm `drift` raises an issue.

## Go-live checklist (before the first real Prod promotion)

Platform
- [ ] `bootstrap/` applied; bucket, lock table, KMS keys, roles exist; `operator_policy_arn` attached to value owners.
- [ ] `scripts/gh_setup.sh` run; `pre` and `prod` have required reviewers who are not PR authors; deployments limited to `main`.
- [ ] Branch protection on `main`: PR required, `ci` checks required, CODEOWNERS review required.
- [ ] `CODEOWNERS` and every `CHANGE-ME` replaced (`environments/*/backend.hcl`, `.github/CODEOWNERS`).
- [ ] Dev tenant domain added to `forbidden_patterns` for `pre` and `prod` in `config/policy.json`.
- [ ] Master copy of all secrets held in the team password manager (AWS keeps versions, not an independent backup).
- [ ] Someone is watching failed workflow runs and the `auth0-drift` label (add notifications/alerts).

Content
- [ ] Sandbox end-to-end run passed (checklist below), including a rollback and a drift test.
- [ ] First real export reviewed: no unknown IDs, no Dev URLs in actions/templates/custom text, `terraform validate` clean.
- [ ] Every secret and override set (or accepted) for sit, pre, prod; gap report is clean.
- [ ] SIT, Pre, Prod applied from empty and a second plan shows no changes.
- [ ] Applications repointed to each environment's client IDs (apply summary / `terraform output client_ids`) and tested.
- [ ] Custom domains verified (DNS) where used; email provider working per tenant.

Operations
- [ ] Approvers have read "A deploy is stuck waiting" and know what to check in the plan (deletes, URLs, connections).
- [ ] Break-glass owner named for urgent Prod fixes ("Urgent prod fix" above).

## Roles and responsibilities

| Task | Owner |
|---|---|
| Change configuration | Auth0 developer, in Dev only |
| Review export PR and plans | Reviewer from CODEOWNERS |
| Set/rotate secrets and values | Value owner (has the operator policy) |
| Approve Pre / Prod | Listed reviewers on the GitHub environment |
| Policy, roles, bootstrap, upgrades | Platform owner |

## A tenant was deleted and recreated (e.g. demo-platform expiry)

Terraform's state for that environment still describes the old tenant, so plans would try to update objects that no longer exist.
1. Recreate the tenant (same domain if possible); create its M2M apps; update `set-domain` / `put-m2m` in AWS.
2. Ask the maintainers to reset that environment's state (remove `auth0/<env>/terraform.tfstate` from the versioned S3 bucket, after
   taking a copy), or restore the objects by re-adopting.
3. Run `adopt-existing-resources` for the environment, then `make plan ENV=<env>`; the plan should show creating everything.
4. Re-run `deploy` (Sit/Pre/Prod approvals apply as usual). Client IDs change; repoint apps.
The Dev configuration is never lost because it is in git (re-export), and values are in AWS.

## Errors seen on real applies, and what they mean

| Error | Meaning and fix |
|---|---|
| `Saved plan is stale` | State changed after the plan (another apply, or an interrupted one). Re-run `make plan ENV=<env>`; in the pipeline just re-run the workflow. |
| `403 ... account is not allowed to perform this operation` | A setting that needs an entitlement the target tenant lacks. Probe with a minimal Management API create, adding settings one by one; then drop it with an `omit_attrs` / `omit_default_blocks` rule in `config/transform.json` and re-run the transform. (Example: `allow_online_access = false` on an API.) |
| `403 ... requires a page template` (screen partials) | Universal Login screen partials need a page template. Empty partials are skipped automatically (`skip_unless_has`); real ones need the template exported too. |
| `404 ... resource server does not exist` | Creation order problem. The transform points grants/scopes at the API resource to prevent it; if it appears for another resource type, add it to `depends_on` in `config/transform.json`. |
| `Connection with non empty enabled clients` | Old authoritative `auth0_connection_clients` against a connection that already has apps. Re-export: the transform now emits one `auth0_connection_client` per pair, and `make adopt` imports pairs that already exist. |
| `authorization_details_types can be set for ... subject_type: user only` | An empty list the API rejects; handled by an `omit_attrs` rule. |
| Policy: `DESTROY blocked` | The plan deletes something. If expected (cleanup, intended removal), run with `ALLOW_DESTROY=true`; if the objects never really existed, `terraform state rm` them instead. |
| `CERTIFICATE_VERIFY_FAILED` from a script | The Python install has no CA bundle; the scripts already fall back to the OS bundle (`scripts/netutil.py`). Set `SSL_CERT_FILE` for a corporate proxy CA. |

## Partly applied environment: how to recover
A failure leaves the objects that did succeed in place and recorded in state. Fix the cause, run `make plan ENV=<env>`, check the plan, and apply again. Re-run
`make adopt ENV=<env>` first if objects now exist in the tenant that the state does not know about. Do not delete the tenant objects by hand.

## Fork pull requests

AWS roles trust only same-repo PRs, so forks get static checks but no plans.
