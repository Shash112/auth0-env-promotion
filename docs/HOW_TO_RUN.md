# How to run this: simple version

This project copies the setup of your **Dev** Auth0 tenant into **SIT**, then **Pre**, then **Prod**.
You change things in Dev. The pipeline does the rest. Pre and Prod wait for someone to click *Approve*.

Technical details: [TECHNICAL.md](TECHNICAL.md). Full first-time guide: [SETUP.md](SETUP.md).

---

## The 4 words you need

- **Tenant**: one Auth0 account (Dev, SIT, Pre, Prod).
- **Export**: read Dev and turn it into code.
- **Plan**: a preview of what would change. Changes nothing.
- **Apply**: make a tenant match the code.

---

## A. Everyday use (most people only need this)

1. **Change Dev.** Edit apps, connections, actions, etc. in the Auth0 dashboard of the **Dev** tenant. Never edit `modules/tenant_config/` by hand.
2. **Run the export.** In GitHub: *Actions → export-from-source → Run workflow*. (It also runs every Monday.)
   It opens a **pull request** with the changes.
3. **Read the pull request.** Look at:
   - the code changes,
   - the **value-gap comment** (missing secrets or values for sit/pre/prod),
   - the **plan comments** for sit, pre, prod.
4. **Fill in missing values in AWS** (see section C). Push the PR again or wait for the checks to re-run until the gap errors are gone.
5. **Merge the pull request.**
6. **Watch the deployment** (*Actions → deploy*):
   - **SIT** deploys by itself.
   - **Pre** waits: a reviewer clicks *Approve* after reading the plan.
   - **Prod** waits: a reviewer clicks *Approve* after reading the plan.
7. **Repoint your apps.** Each apply prints the new **client IDs** of that tenant in the run summary. Apps in that environment must use them.

If something fails, the run stops and nothing later is touched. See the troubleshooting table at the bottom.

---

## B. One-time setup (platform owner)

You need: an AWS account, a GitHub repo, four Auth0 tenants, and admin rights.

1. **Install tools** on your machine and check:
   ```sh
   make tools
   make doctor
   ```
2. **Log in to AWS** (`aws configure` or SSO).
3. **Create Auth0 machine-to-machine apps** in each tenant (Dev, SIT, Pre, Prod), allowed to use the *Auth0 Management API*.
   Dev needs read access. Targets need read + write. Note each Client ID and Client Secret.
4. **Edit placeholders**: replace every `CHANGE-ME` in `.github/CODEOWNERS` and `environments/*/backend.hcl`. Add your Dev domain to `forbidden_patterns` in `config/policy.json`.
5. **Create the AWS pieces** (state bucket, lock table, keys, roles):
   ```sh
   cd bootstrap
   terraform init
   terraform apply -var bucket_name=<bucket> -var lock_table_name=<table> -var github_repo=<owner/repo>
   cd ..
   ```
   Give the printed `operator_policy_arn` to whoever will enter values.
6. **Store each tenant's domain and credentials in AWS**:
   ```sh
   for e in dev sit pre prod; do
     python3 scripts/env_values.py set-domain $e <tenant-domain>
     python3 scripts/env_values.py put-m2m $e          # asks for client id and secret (hidden)
   done
   for e in sit pre prod; do python3 scripts/env_values.py put-m2m $e --creds m2m-plan; done
   ```
7. **Test each tenant connection:**
   ```sh
   make smoke ENV=dev      # then sit, pre, prod
   ```
   A "403" tells you which Management API permission is missing.
8. **Set up GitHub** (approvals and variables):
   ```sh
   scripts/gh_setup.sh --account-id <aws-account-id> --region <region> \
       --pre-reviewers alice,bob --prod-reviewers carol,dave
   ```
   Then turn on branch protection for `main` (require a PR and the `ci` checks).
9. **First export:** run the `export-from-source` workflow, fill values (section C), merge.
10. **Adopt defaults in new tenants:** run the `adopt-existing-resources` workflow for `sit`, `pre`, `prod` and merge those PRs **before** the first deploy.
    (New tenants already contain a default connection and app; this prevents "already exists" errors.)

---

## C. Entering secrets and environment values (value owner)

Some things cannot be copied from Dev: passwords/keys for connections and providers, and URLs that differ per environment.
They live in AWS, never in git.

```sh
# See what exists for an environment (secret values are never shown)
python3 scripts/env_values.py show pre

# Set a secret (you type it at a hidden prompt)
python3 scripts/env_values.py put-secret pre auth0_connection.google_oauth2.options.client_secret

# Set an environment-specific value, e.g. callback URLs
python3 scripts/env_values.py put-override pre auth0_client.web_app.callbacks '["https://pre.example.com/cb"]'

# Check everything required is present
make check ENV=pre
```

The names to use are listed in `config/secrets.catalog.json` and `config/overrides.catalog.json`, and in the PR's value-gap comment.

- A value that should **stay the same as Dev** on purpose → list its key in `environments/<env>/overrides.accept`.
- A secret you **don't need** → list its key in `environments/<env>/secrets.ignore`.
- **Pre and Prod fail** if a secret is missing or an override is unset and not listed above. **SIT only warns.**

---

## D. Running things from your own machine

Needs AWS login on your machine.

| I want to… | Run |
|---|---|
| Check my machine | `make doctor` |
| Run unit tests | `make test` |
| Check the code is valid (offline) | `make validate` |
| Export Dev and regenerate the code | `make export` |
| See what would change in SIT | `make plan ENV=sit` |
| See what values AWS holds | `make show ENV=pre` |
| Test a tenant's connection | `make smoke ENV=sit` |
| Adopt default resources in a new tenant | `make adopt ENV=sit` |

Applying to a tenant is meant to be done by the pipeline, not by hand.

---

## E. Safety rules you will run into

- **No deletions** in SIT/Pre/Prod. If a plan deletes something, it fails. If it is intended, run *deploy* manually and tick **allow_destroy**.
- **No Dev or localhost URLs** in Pre/Prod. Set the proper override.
- **The plan you approve is the plan that runs.** If anything changes while waiting for approval, the run stops; just re-run it.
- **Don't edit or delete Terraform state** (kept in AWS S3).
- A **daily drift check** opens a GitHub issue if someone changed a tenant by hand.

---

## F. When something goes wrong

| What you see | What to do |
|---|---|
| "Value gaps … ERROR" on the PR | Add the missing value in AWS (section C), or list it in `secrets.ignore` / `overrides.accept`. |
| "POLICY VIOLATION: DESTROY blocked" | Check the plan is really meant to delete. If yes, manual deploy with *allow_destroy*. |
| "POLICY VIOLATION: FORBIDDEN pattern" | A localhost/Dev URL would reach Pre/Prod. Set the override for that environment. |
| "The plan changed since it was reviewed" | Re-run the workflow. |
| "Not authorized to perform sts:AssumeRoleWithWebIdentity" | Check `github_repo` in `bootstrap/` and the GitHub environment names. |
| "already exists (409)" on apply | Run `adopt-existing-resources` for that environment and merge. |
| `AccessDenied` on your laptop | Ask an admin to attach the `operator_policy_arn` to you. |
| Export PR has no checks | Add repo secret `EXPORT_PR_TOKEN` (a token that can trigger workflows). |
| Smoke test shows 403 | Give the Auth0 M2M app the missing Management API permission. |

More cases: [RUNBOOK.md](RUNBOOK.md).
