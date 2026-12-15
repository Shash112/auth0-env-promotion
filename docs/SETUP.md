# Complete setup guide: from zero to production

This guide assumes **nothing** is set up: a clean machine, no tenants, no AWS resources, no GitHub repo. Follow the phases in order.
Each phase ends with a **checkpoint**; do not continue until it passes. Commands are for macOS and Linux
(on Windows use **WSL2 with Ubuntu** and follow the Linux commands).

Typical effort: Phases 0 to 5 about one working day (most of it building the Dev test items and reviewing the first export);
Phases 6 to 9 about half a day plus approver time. Running cost of the AWS side is roughly USD 10 per month
(secrets, KMS keys, parameters; state and snapshots are cents).

> **Your environment: Okta partner demo platform (demo.okta.com).** Tenants such as `dev.cic-demo-platform.auth0app.com` are normal
> Auth0 (Okta Customer Identity Cloud) tenants on a private instance, so this project applies unchanged. The only differences are
> **where you create tenants** (the demo.okta.com portal, not manage.auth0.com), the **domain format** (`<name>.cic-demo-platform.auth0app.com`),
> and a few platform questions to confirm (see "Demo-platform checks" in Phase 2). Everywhere this guide says "domain", use that full host
> name without `https://`. This guide works the same for ordinary `*.auth0.com` tenants.

```
Phase 0  worksheet + get the project onto the machine
Phase 1  install tools                    (make doctor)
Phase 2  Dev Auth0 tenant + the items to promote
Phase 3  AWS: state, secrets, values      ─ all local work: fast to fix ─┐
Phase 4  first export of Dev  → Checkpoint A                              │
Phase 5  SIT tenant, applied locally → Checkpoint B                       ┘
Phase 6  GitHub: repo, AWS login roles, approvals, branch protection
Phase 7  Pre and Prod tenants
Phase 8  first pipeline run: SIT → approve Pre → approve Prod
Phase 9  go-live and hand-over
Appendix A  continue/rebuild on another machine   Appendix B  cheat sheet   Appendix C  troubleshooting
```

**Why GitHub comes late:** the export/transform is the part most likely to need fixes, and it is far faster to fix locally than by
re-running workflows. Move the code to GitHub after Checkpoint B.

## What lives where (read once)

| Lives **in the repo** (git) | Lives **outside** the repo: you create/own it |
|---|---|
| Terraform code, scripts, workflows, docs, tests | Auth0 tenants (Dev, SIT, Pre, Prod) and their M2M apps |
| Generated config from Dev (`modules/tenant_config/`) | AWS: state bucket, lock table, KMS keys, secrets, parameters, IAM roles |
| Lists of required secrets/values (names only) | The **values**: Auth0 credentials, tenant secrets, per-env URLs (all in AWS) |
| Per-env files: `backend.hcl`, `secrets.ignore`, `overrides.accept`, `imports.tf` | GitHub settings: environments/approvers, branch protection, repo variables |
| | Your master copy of all secrets (password manager) |

Nothing secret is ever committed. GitHub stores **no** secrets; AWS does.

---

## Phase 0: Worksheet and getting the project

### 0.1 Fill in this worksheet before you start (you will type these values many times)

| Item | Your value |
|---|---|
| Auth0 region / instance (same for all four tenants; cannot be changed later) | e.g. `eu`, or the `cic-demo-platform` instance |
| Dev / SIT / Pre / Prod tenant domains (bare host, no `https://`) | e.g. `dev.cic-demo-platform.auth0app.com`, `sit.cic-demo-platform.auth0app.com`, `pre.…`, `prod.…` (or `acme-dev.eu.auth0.com` on a standard account) |
| AWS account id and region | e.g. `123456789012`, `eu-west-1` |
| State bucket name (globally unique) | e.g. `acme-auth0-terraform-state` |
| Lock table name | e.g. `acme-auth0-terraform-locks` |
| GitHub repo (`owner/name`) | e.g. `acme/auth0-promotion` |
| Pre approvers / Prod approvers (GitHub usernames; not the PR authors) | |
| Platform owner team handle (for CODEOWNERS) | |
| Who sets values in AWS ("value owners") | |

### 0.2 Get the project onto the machine
```sh
git clone <repo-url> auth0-promotion && cd auth0-promotion        # from GitHub / GitLab / any git server
# or the project only exists as a folder or zip somewhere else:
#   there:  git init && git add -A && git commit -m "baseline" && git bundle create auth0-promotion.bundle --all
#   here:   git clone auth0-promotion.bundle auth0-promotion && cd auth0-promotion
# (a plain zip also works: unzip, then inside it run: git init && git add -A && git commit -m baseline)
git branch -M main                                                 # make sure the default branch is called main
```
Never copy `.terraform/`, `exports/`, `*.tfstate` or `plan.json` between machines; they are rebuilt and gitignored.

---

## Phase 1: Tools

Required: **git, make, jq, python 3.10+, Terraform 1.17.3** (CI pins this; 1.5+ works), **Auth0 CLI 1.40.0** (CI pins this; use the
same so local and CI exports match), **AWS CLI v2**, **GitHub CLI (`gh`)**. No Python packages are needed.

### Recommended: no Homebrew, no admin rights (macOS and Linux)
One script installs the pinned versions of **Terraform, Auth0 CLI, AWS CLI v2, GitHub CLI and jq** into your home folder
(`~/.local/bin`), verifies every download (checksums, or Amazon's code signature for the AWS CLI), and skips anything you already have:
```sh
scripts/install_tools.sh --dry-run      # shows what it would install; changes nothing
scripts/install_tools.sh                # installs what is missing into ~/.local/bin
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc     # only if the script says ~/.local/bin is not on your PATH (bash: ~/.bashrc)
```
It does not need `sudo`. **git, make and python3** are not installed by it: on macOS they come with the Xcode Command Line Tools
(`xcode-select --install`; if that needs admin rights ask IT, or check `git --version`/`make --version` first as they are often already there),
on Linux with the system package manager. Options: `--only aws,jq`, `--prefix DIR`, `--force` (reinstall).

### Alternative: macOS with Homebrew
```sh
brew install git make jq python@3 awscli gh tfenv
tfenv install 1.17.3 && tfenv use 1.17.3
brew tap auth0/auth0-cli && brew install auth0
auth0 --version         # if this is not 1.40.0, use scripts/install_tools.sh --only auth0 --force
```

### Alternative: Linux / WSL2 by hand (Debian/Ubuntu shown)
```sh
sudo apt-get update && sudo apt-get install -y git make jq python3 unzip curl
# then either run scripts/install_tools.sh (no sudo for the rest), or install the tools yourself:
# Terraform 1.17.3  (ARM machine: use linux_arm64, see the lock-file note below)
curl -fsSLo /tmp/tf.zip https://releases.hashicorp.com/terraform/1.17.3/terraform_1.17.3_linux_amd64.zip
unzip -o /tmp/tf.zip -d /tmp && sudo install /tmp/terraform /usr/local/bin/terraform
# Auth0 CLI 1.40.0 (checksum verified)
v=1.40.0; f=auth0-cli_${v}_Linux_x86_64.tar.gz; b=https://github.com/auth0/auth0-cli/releases/download/v${v}
curl -fsSLo /tmp/$f $b/$f && curl -fsSLo /tmp/checksums.txt $b/checksums.txt
(cd /tmp && grep " $f\$" checksums.txt | sha256sum -c -) && tar -xzf /tmp/$f -C /tmp auth0 && sudo install /tmp/auth0 /usr/local/bin/auth0
# AWS CLI v2
curl -fsSLo /tmp/awscliv2.zip https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip && unzip -o -q /tmp/awscliv2.zip -d /tmp && sudo /tmp/aws/install
# GitHub CLI: https://github.com/cli/cli/blob/trunk/docs/install_linux.md
```
> **Lock-file note:** the committed provider lock files cover linux_amd64, darwin_arm64 and darwin_amd64. On Linux ARM, run
> `terraform providers lock -platform=linux_arm64` (in the repo root and in `bootstrap/`) and commit the result.

### Log in to AWS with access keys (`aws configure`)

This project only needs working AWS credentials and a default region on your machine; it does not matter how they were obtained.
This guide uses an IAM user with an access key (`aws configure`). The pipeline never uses keys (GitHub logs in to AWS through OIDC roles
created in Phase 6), so the key below is only for **you** running commands locally.

**1. Get an IAM user and access key.** If you are the AWS admin, create them; otherwise ask your admin for them:
   AWS Console → **IAM → Users → Create user** (e.g. `auth0-setup-<yourname>`, no console access needed) → grant permissions
   (see the table below) → open the user → **Security credentials**:
   - **Assign an MFA device**, then
   - **Create access key** → use case **Command Line Interface** → copy the **Access key ID** and **Secret access key** (shown once;
     store them in your password manager).

**2. Configure the CLI** (writes to `~/.aws/credentials`, outside the repo, so nothing is ever committed):
```sh
aws configure                      # prompts: Access Key ID, Secret Access Key, Default region (e.g. eu-west-1), Output format (json)
aws sts get-caller-identity        # must print your user ARN and the account you expect
aws configure get region           # must print the region; if empty: aws configure set region <region>
```
Using several AWS accounts? Use a named profile: `aws configure --profile acme`, then `export AWS_PROFILE=acme` in each terminal.
If your organisation hands out **temporary** keys (key + secret + session token), run `aws configure` and then
`aws configure set aws_session_token <token>`; repeat when they expire.

The value tool calls the `aws` CLI directly, so a default region **must** be set (`aws configure set region …` or `AWS_REGION`).

**3. Keep the keys safe** (they are long-lived, so anyone holding them has that user's AWS access):
- One dedicated IAM user per person, **MFA on**, never the root account, never shared, never pasted into chat, tickets or git.
- Give **admin-level rights only for Phase 3 and 6** (the bootstrap creates S3, DynamoDB, KMS, Secrets Manager, SSM and IAM resources).
  Afterwards remove them and keep only the `operator_policy_arn` policy (enough to set values with `env_values.py`).
- **Rotate** the key about every 90 days (IAM → user → Security credentials → create a new key, update `aws configure`, delete the old one),
  and delete it when the person leaves the project.
- If a key may have leaked: IAM → user → Security credentials → **Deactivate** it immediately, then create a new one.

> Prefer short-lived logins? `aws configure sso` followed by `aws sso login` also works with everything in this guide; use it if your
> organisation provides IAM Identity Center. Nothing else in the guide changes.

### Accounts and permissions you need before starting
| System | You need |
|---|---|
| Auth0 | an account that can create 4 tenants on the **same plan and region/instance**: the demo.okta.com partner portal, or a standard Auth0 account |
| AWS | an **IAM user with an access key** (Phase 1). For setup (Phases 3 and 6): admin-level rights (S3, DynamoDB, KMS, Secrets Manager, SSM, IAM), removed afterwards. Day to day: only the value-operator policy from Phase 3 |
| GitHub | repo admin. **Required reviewers on environments need a public repo or a paid GitHub plan (Team/Enterprise) for private repos**; on the Free plan the Pre/Prod approval gates cannot be enforced |

### Verify the machine
```sh
make doctor                     # tools, versions, placeholders, unit tests. Re-run until it prints "Ready."
```
(`CHANGE-ME` warnings are expected until Phase 3.)

---

## Phase 2: Dev tenant and the test items

### 2.1 Create the Dev tenant
1. **Demo platform:** sign in at **demo.okta.com**, use its create tenant/environment option, and create the Dev tenant
   (e.g. `dev`, giving `dev.cic-demo-platform.auth0app.com`). Use one consistent naming pattern for all four (`dev`, `sit`, `pre`, `prod`);
   if a name is taken, add a prefix and keep it for all four. Open the tenant's dashboard from the portal.
   **Standard Auth0 account:** https://manage.auth0.com → account menu → **Create tenant**, choosing your worksheet region.
2. Note the **domain** (Applications → any application → Settings → Domain). It is the bare host name, e.g. `dev.cic-demo-platform.auth0app.com`.
3. Confirm the plan includes the features you need: Actions, Forms/Flows, Event Streams, Custom Phone Provider,
   Custom Email Provider (and Organizations if used). Create SIT/Pre/Prod on the **same plan**, or applies will fail.

#### Demo-platform checks (ask the platform owner or test; write the answers in the worksheet)
- **Lifetime:** do demo tenants expire or get reclaimed? If a tenant can be deleted, keep the Dev configuration in git (the export does this)
  and know that a recreated SIT/Pre/Prod tenant needs its Terraform state reset and its defaults re-adopted (see `docs/RUNBOOK.md`,
  "A tenant was deleted and recreated").
- **Feature limits:** some features may be disabled or limited on demo tenants (custom domains, some providers). Anything you cannot create in
  Dev cannot be promoted; `make smoke` (Phase 3) shows which Management API areas a tenant exposes.
- **Management API / M2M apps:** you must be able to create a Machine-to-Machine app and authorize it on the Auth0 Management API (2.2). If
  the platform blocks this, Terraform cannot work and you need to ask the platform owner.
- **Same instance:** create all four tenants on the same instance/region so features and domains behave alike.

### 2.2 Create the Dev export M2M application
Applications → Applications → **Create Application → Machine to Machine** → name `terraform-export` → authorize the
**Auth0 Management API** and grant the **read** permissions (for the first test select all `read:*`; tighten later). Copy
**Domain, Client ID, Client Secret** into your password manager now (stored in AWS in Phase 3).

### 2.3 Build the items in Dev
Use simple test values; fake credentials are fine. ◆ = contains a **secret** or **per-environment value** (exercises the pipeline).

| # | Item | Create in Dev | Tests |
|---|---|---|---|
| 1 | **API** | Applications → APIs: identifier `https://api.<client>.test`, scopes `read:items`, `write:items` | scopes, client grant |
| 2 | **Apps** | (a) Single Page App ◆ and (b) Regular Web App ◆, each with callbacks/logout/origins `http://localhost:3000` and `https://dev.example.com`; (c) M2M app authorised for the API | URL overrides, grants, new client IDs |
| 3 | **Connections** (no users) | (a) Database `app-db` (enable on the apps); (b) Social `google-oauth2` ◆ with fake client ID/secret; (c) optional Enterprise OIDC ◆ with fake issuer/secret | secrets, client-ID/issuer override |
| 4 | **Actions** | Post-Login action ◆ reading a secret `API_KEY` and a URL; **Deploy**, then bind it into the Login flow | action secrets, trigger bindings |
| 5 | **Forms** | Actions → Forms: one simple form (add Flows/vault connection only if you will really use them) | forms/flows |
| 6 | **Event stream** | Event Streams: a Webhook stream ◆ with URL and auth token | **known gap** (2.4) |
| 7 | **Log stream** | Monitoring → Streams: Custom Webhook ◆ with URL and authorization token | secrets, URL override |
| 8 | **Custom phone provider** | Branding → Phone Provider: Custom ◆ (credentials/action as your provider requires), plus phone message templates if used | secrets |
| 9 | **Custom email provider** | Branding → Email Provider ◆ with credentials and from-address; for the *custom* type, create/deploy its action and bind it to the Custom Email Provider trigger | secrets, from-address override |
| 10 | **Prompts** | Branding → Universal Login: choose the experience; edit Login prompt custom text in one language | prompts, custom text |
| 11 | **Templates** | (a) Email templates (Verification, Welcome): edit subject/body; (b) Universal Login page template, if used | email templates, branding |

> Assumption to confirm: "Template" = email templates + the Universal Login page template.

Write down which ◆ values you expect to differ per environment and which are secrets; you compare this list with the export in Phase 4.

### 2.4 Event streams
The Auth0 CLI exporter does not export Event Streams, so `scripts/export_extra.py` (run automatically by `make export`) reads them from the
Management API and adds them to the export. Webhook, EventBridge and Action destinations are supported; the webhook token is a secret and the
endpoint is a per-environment value, like the other integrations. If the export app cannot read event streams, grant it `read:event_streams`.

### Checkpoint 2
- [ ] Dev tenant exists; export M2M app created with read permissions; credentials saved in the password manager. - Done
- [ ] All 11 items exist in Dev; the Post-Login action is deployed and bound. - Done
- [ ] You have the expected-secrets and expected-per-environment-values list. - Done

---

## Phase 3: AWS

Use one AWS account (a sandbox first) and one region (from your worksheet).

### 3.1 Point the repo at your names
In `environments/sit/backend.hcl`, `environments/pre/backend.hcl`, `environments/prod/backend.hcl` replace the `CHANGE-ME`
bucket and lock table and set `region`. Keep the different `key` in each file.

### 3.2 Create the AWS side (bootstrap)
```sh
cd bootstrap
terraform init
terraform apply -var bucket_name=<bucket> -var lock_table_name=<table> -var region=<region>
terraform output operator_policy_arn
cd ..
```
Creates: the state bucket and lock table, a KMS key per environment (`dev`, `sit`, `pre`, `prod`), empty secret containers,
placeholder parameters, the export-snapshot lifecycle rule, and a **value-operator IAM policy**. Review the plan before typing `yes`.
(The GitHub login roles are created later, in Phase 6.)

**Give value owners access:** attach the `operator_policy_arn` policy to the IAM group/role your value owners use (with SSO:
add it to their permission set; with IAM users: attach it to a group they belong to). You, as the admin who ran the bootstrap, already have access. For an IAM user:
`aws iam attach-user-policy --user-name <user> --policy-arn <operator_policy_arn>`. After setup, remove the temporary admin-level rights
from your own setup user (see "Keep the keys safe" in Phase 1).

> You will see a Terraform warning that `dynamodb_table` is deprecated in favour of `use_lockfile`. DynamoDB locking still works in
> Terraform 1.17.3; it is kept as the chosen design. Switching later is a small change in `backend.tf`, `bootstrap/` and the IAM policies.

### 3.3 Move the bootstrap's own state into the bucket (once; makes the AWS setup manageable from any machine)
```sh
cd bootstrap
cp backend.tf.example backend.tf
terraform init -migrate-state \
  -backend-config="bucket=<bucket>" -backend-config="key=bootstrap/terraform.tfstate" \
  -backend-config="region=<region>" -backend-config="dynamodb_table=<table>" -backend-config="encrypt=true"
cd ..
```
Answer `yes` to copy the state. Commit `bootstrap/backend.tf`. On any other machine, run the same `terraform init` (without `-migrate-state`).

### 3.4 Store Dev's connection details
```sh
python3 scripts/env_values.py set-domain dev <dev.cic-demo-platform.auth0app.com>   # bare host, no https://
python3 scripts/env_values.py put-m2m dev          # prompts: client id, then hidden client secret
python3 scripts/env_values.py show dev             # prints the domain
make smoke ENV=dev                                 # token + read probes against Dev's Management API
```
`make smoke` proves the domain is right, the credentials work and the M2M app has the permissions this project needs. Read its output:
`FAIL … 403` names a scope to grant to the M2M app on the Auth0 Management API; `404` means the feature is not on that tenant. Fix every
FAIL for items you plan to use before continuing. (For Dev it uses the single credential set you stored; for sit/pre/prod it uses the plan credentials.)
Note: **Dev has only one credential set** (`put-m2m dev`). The extra `--creds m2m-plan` set exists only for sit, pre and prod.
Secret values are always typed at a hidden prompt (or piped on stdin), never put on a command line.

### Checkpoint 3
- [ ] `make doctor ARGS=--aws` reports your AWS login and readable dev values.
- [ ] Bootstrap state is in S3 and `bootstrap/backend.tf` is committed.

---

## Phase 4: First export, locally (Checkpoint A)

```sh
git add -A && git commit -m "template baseline"      # skip if nothing to commit
make test                                            # expect OK
make export SRC=dev                                  # logs in, exports Dev, transforms
```
Review (the most important review of the project):

1. `ls modules/tenant_config/`: expect `auth0_action.tf`, `auth0_trigger_actions.tf`, `auth0_form.tf`, `auth0_client.tf`,
   `auth0_client_grant.tf`, `auth0_resource_server.tf`, `auth0_connection.tf`, `auth0_log_stream.tf`, `auth0_phone_provider.tf`,
   `auth0_email_provider.tf`, `auth0_email_template.tf`, `auth0_prompt*.tf`, `auth0_branding*.tf`. Compare with your 11 items.
2. `cat exports/dev/transform-report.txt`. Each line starts with a tag:
   - `SECRET`: a secret the target tenants must be given (listed in `config/secrets.catalog.json`). Expect only the secrets of integrations
     you really use.
   - `NOT-APPLICABLE`: a secret field the exporter lists for every resource (e.g. Datadog keys on a webhook log stream) that does not apply to
     you. These come from `secrets_not_applicable` in `config/transform.json`; **review that list**: if you do use that integration, delete its
     pattern and re-run `python3 scripts/transform.py --export-dir exports/dev --source-domain <dev domain>`.
   - `SKIPPED`: platform or tooling objects that are deliberately **not** promoted (Auth0's own dashboard/management apps, the built-in Management
     API, demo-platform apps and log streams, your own `terraform-export` app). Controlled by `skip_names`/`skip_types` in `config/transform.json`.
     Client **secrets** (`auth0_client_credentials`) are never promoted: each tenant generates its own.
   - `DROPPED` / `TRIMMED`: something that pointed at a skipped object (a client grant for a skipped app; a skipped app's ID in a connection's
     enabled-apps list) was removed so nothing in the target refers to an object that does not exist there.
   - `HOSTNAME`: another tenant/regional host name left in the config; check it is meant to be there.
3. `config/secrets.catalog.json` and `config/overrides.catalog.json`: compare with the Phase 2 lists.
4. Search for Dev leftovers: `grep -rniE "localhost|dev\.example|auth0(app)?\.com|<your dev domain>" modules/tenant_config`
   (the Dev domain itself should already be replaced by a variable; any other tenant host name that remains is a leftover).
5. `make validate`: the generated code must validate.

Real-world note from the first export of the demo-platform Dev tenant: ~88 objects were exported, of which 16 were platform/tooling or client-secret
objects that are intentionally not promoted; after triage 72 resources, 4 required secrets and 10 per-environment values remained. Two Dev data
issues are worth checking in the Dev dashboard: the email provider's from-address must be a real email address, and any `localhost` URLs
(they are allowed in Dev but are blocked from Pre/Prod by policy, so each environment needs its own URLs).

If something is wrong or missing, send the maintainers the command, the full output, the file list and `transform-report.txt` (never
secret values). They fix the transform; re-run `make export SRC=dev` until the review is clean. **Commit the result.**

### Checkpoint A
- [ ] Export succeeds and `make validate` passes.
- [ ] Every item is represented (event streams excepted until the supplementary exporter exists).
- [ ] No unexpected Dev URLs/IDs; secrets and overrides lists match your expectations.

---

## Phase 5: SIT tenant, applied locally (Checkpoint B)

### 5.1 Create the SIT tenant and its M2M apps
Same region/plan as Dev. Create two Machine-to-Machine apps on the Management API: `terraform-apply` (all read/create/update/delete
permissions; tighten later) and `terraform-plan` (read only).

### 5.2 Store SIT's connection details
```sh
python3 scripts/env_values.py set-domain sit <sit.cic-demo-platform.auth0app.com>
python3 scripts/env_values.py put-m2m sit                      # apply app
python3 scripts/env_values.py put-m2m sit --creds m2m-plan     # plan app (both are required; may be the same app for a first test)
make smoke ENV=sit                                             # must pass before continuing
```
### 5.3 Adopt what a fresh tenant already contains
```sh
make adopt ENV=sit      # writes environments/sit/imports.tf (e.g. the default database connection, Default App)
```
### 5.4 Set SIT's secrets and per-environment values
```sh
make check ENV=sit                                                           # lists what is missing
python3 scripts/env_values.py put-secret   sit <secret key>                  # hidden prompt
python3 scripts/env_values.py put-override sit <override key> '<json value>' # e.g. '["https://sit.example.com/cb"]'
```
Keys come from `config/secrets.catalog.json` / `config/overrides.catalog.json`. A value that should stay equal to Dev goes in
`environments/sit/overrides.accept`; an unused secret in `environments/sit/secrets.ignore`. Repeat until `make check ENV=sit` is clean.

### 5.5 Plan, apply, verify
```sh
make plan ENV=sit        # read the whole plan; nothing should be unexpected
make apply ENV=sit       # the first apply is done locally to learn fast; from Phase 6 only the pipeline applies
make plan ENV=sit        # the SECOND plan must show "No changes"
terraform output client_ids      # SIT's new client IDs (run after make plan ENV=sit has initialised that environment)
```
Open the SIT dashboard: all 11 items exist with SIT's values; the apps work with SIT's **new client IDs**.

#### What to expect on a first real apply (learned from the first live run)
- **Fake credentials are accepted** at creation time (Twilio, SendGrid, webhook tokens): Auth0 only fails when a message is actually sent.
- **It can take more than one apply** and still be fine. A failure on one object does not stop the others; fix the cause, then re-plan and re-apply.
- **`Saved plan is stale`**: the state changed after the plan (usually an apply you already ran). Just run `make plan ENV=<env>` again; never re-use an old `tfplan`.
- **A plan with deletions is blocked by policy.** Cleanup deletions after a partial apply are legitimate: run `ALLOW_DESTROY=true make plan ENV=<env>` after reading the plan.
  If the objects were never really created (e.g. a failed 403 create left a record in state), forget them with `terraform state rm <address>` instead of deleting.
- **`403 ... account is not allowed to perform this operation`** means a setting needs an entitlement the tenant lacks. Find it by creating a minimal object through the
  Management API and adding settings one at a time, then add an `omit_attrs` rule in `config/transform.json` (see `docs/RUNBOOK.md`).
- **Order matters, so the transform adds references.** Grants and scopes point at the API resource, connection links are one resource per app/connection pair, and
  screen partials wait for branding. Plain-text references cause parallel-creation errors such as `404 resource does not exist`.
- **Auth0 enables new apps on connections automatically.** The pair resources add apps but never remove any, so an app Dev deliberately keeps *disabled* on a
  connection is not enforced in the target.

### Checkpoint B
- [ ] SIT applied cleanly; a second `make plan ENV=sit` prints `No changes. Your infrastructure matches the configuration.`
- [ ] Items verified in the SIT dashboard; values are SIT's, not Dev's.
- [ ] Every manual fix you had to make is reported to the maintainers (it becomes a transform fix).

**→ Now move the code to GitHub.** Commit everything first: `git add -A && git commit -m "first export and SIT"`.

---

## Phase 6: GitHub

### 6.1 Create the repository and push
```sh
gh auth login
gh repo create <owner>/<name> --private --source . --remote origin
git push -u origin main
```
Edit the `CHANGE-ME` owners in `.github/CODEOWNERS` (your platform team) and commit.

### 6.2 Create the AWS login roles for GitHub (OIDC)
```sh
cd bootstrap
terraform init -backend-config="bucket=<bucket>" -backend-config="key=bootstrap/terraform.tfstate" \
  -backend-config="region=<region>" -backend-config="dynamodb_table=<table>" -backend-config="encrypt=true"
terraform apply -var bucket_name=<bucket> -var lock_table_name=<table> -var region=<region> -var github_repo=<owner>/<name>
cd ..
```
If the AWS account already has the GitHub OIDC provider, add `-var create_oidc_provider=false`. Review the plan: it should only add roles and
the provider.

### 6.3 Create the approval gates and repo variables
```sh
scripts/gh_setup.sh --account-id <aws account id> --region <region> \
    --pre-reviewers alice,bob --prod-reviewers carol,dave
```
Creates GitHub environments `sit` (no approval), `pre` and `prod` (required reviewers, `main` only) and the variables `AWS_ACCOUNT_ID` and
`AWS_REGION`. **No secrets are stored in GitHub.** (Needs a plan that supports environment reviewers; see Phase 1.)

### 6.4 Repository settings (GitHub UI)
- **Settings → Actions → General → Workflow permissions:** tick **Allow GitHub Actions to create and approve pull requests**
  (the export workflow needs it), or add a repo secret `EXPORT_PR_TOKEN` (fine-grained token / GitHub App token) so CI also runs on the PRs it opens.
- **Settings → Branches → add rule for `main`:** require a pull request, require approval, **require review from Code Owners**,
  dismiss stale approvals, and require status checks (select the `ci` checks after the first PR has run). Do not allow bypass.

### Checkpoint 6
- [ ] Repo pushed; roles created; `gh_setup.sh` ran without errors.
- [ ] Environments `sit`, `pre`, `prod` exist; pre/prod show required reviewers.
- [ ] Branch protection active on `main`.

---

## Phase 7: Pre and Prod tenants

For each of **pre** and **prod**:
1. Create the tenant (same region/plan) and its `terraform-apply` / `terraform-plan` M2M apps.
2. Store its details: `set-domain <env> <domain>`, `put-m2m <env>`, `put-m2m <env> --creds m2m-plan` (as in 5.2) and run `make smoke ENV=<env>`.
3. Adopt defaults: run the GitHub workflow **adopt-existing-resources** for the environment and merge the PR it opens
   (or locally `make adopt ENV=<env>` and commit `environments/<env>/imports.tf`).
4. Set every secret and override (as in 5.4; `make check ENV=<env>` until clean). **Pre and Prod are strict:** a missing value
   fails the pipeline, so decide each deliberately; use `overrides.accept` only for values that really equal Dev's.
5. Add your **Dev tenant's full host name** (e.g. `dev.cic-demo-platform.auth0app.com`) to `forbidden_patterns` for `pre` and `prod` in
   `config/policy.json` and commit. Use the full host, not the shared suffix (`cic-demo-platform.auth0app.com`), which every environment contains.
6. Check: `make plan ENV=<env>` shows only creates you expect (no deletes) and passes policy.

### Checkpoint 7
- [ ] `make check ENV=pre` and `make check ENV=prod` are clean; plans look right.

---

## Phase 8: First pipeline run

1. **Idempotency check:** Actions → **export-from-source** → Run workflow. Nothing changed in Dev since Phase 4, so **no PR (or only
   trivial differences) should open**. Real differences usually mean the local and CI Auth0 CLI versions differ.
2. **First full rollout of Pre and Prod:** Actions → **deploy** → Run workflow (on `main`). SIT should show no changes; **Pre waits**:
   open the run, read the plan, **approve**; then **Prod waits**: read the plan, **approve**. Verify both tenants in their dashboards.
3. **Promotion test:** change something small in Dev (e.g. an email template subject) and run **export-from-source** again.
   A PR opens; check the PR comments (value gaps + plans for sit/pre/prod) and that CI is green. Set any values the gap report asks for,
   merge, then watch **deploy**: SIT applies, approve Pre, approve Prod.
4. **Safety tests** (see "Sandbox end-to-end checklist" in `docs/RUNBOOK.md`): the plan-hash gate, a blocked delete, drift (edit SIT by hand,
   run **drift**), and rollback (`git revert` → PR → merge).

### Checkpoint 8
- [ ] A Dev change reached SIT, Pre (after approval) and Prod (after approval).
- [ ] The safety tests behave as described.

---

## Phase 9: Go-live and hand-over

1. Complete the **Go-live checklist** in `docs/RUNBOOK.md` (branch protection, approvers, alerts, master secrets copy, Dev-URL scan).
2. Point the real client apps at each environment's client IDs (shown in every apply summary); test sign-in against Pre before Prod.
3. Hand over: share `README.md`, this guide and `docs/RUNBOOK.md`; name the platform owner, value owners and approvers; walk the team through
   one export → PR → approve cycle.
4. From now on: **change Dev → export PR → set values → merge → approve Pre → approve Prod.** After Phase 6 none of this needs a laptop
   (values can also be set from AWS CloudShell or the console).

---

## Appendix A: Continue or rebuild on another machine

```sh
# 1. Phase 1: install tools, run `aws configure` with your access key (set a default region)
# 2. get the code
git clone <repo-url> && cd <repo>
# 3. verify
make doctor ARGS=--aws
# 4. only if you will change the AWS setup
cd bootstrap && terraform init -backend-config="bucket=<bucket>" -backend-config="key=bootstrap/terraform.tfstate" \
   -backend-config="region=<region>" -backend-config="dynamodb_table=<table>" -backend-config="encrypt=true" && cd ..
# 5. work normally
make show ENV=sit            # values AWS holds (secret names only)
make plan ENV=sit
```
Not transferred and not needed: tool logins (log in again), `.terraform/` (rebuilt), raw exports (`exports/`; audit copies are in S3), plan files.

If the **AWS account is lost:** re-run Phase 3 (bootstrap), re-enter every secret from your password manager (`put-m2m`, `put-secret`,
`put-override`), then re-adopt/import existing tenant objects. That is an expert recovery task; first try restoring the previous version of
the state files from the versioned bucket.

## Appendix B: Command cheat sheet

| Goal | Command |
|---|---|
| Is this machine ready? | `make doctor` (`ARGS=--aws` to include AWS) |
| Run unit tests / offline validate | `make test` / `make validate` |
| Export Dev into code | `make export SRC=dev` |
| Adopt a fresh tenant's defaults | `make adopt ENV=<env>` |
| What is missing for an environment? | `make check ENV=<env>` |
| What values does AWS hold? | `make show ENV=<env>` |
| Set a secret / override | `python3 scripts/env_values.py put-secret <env> <key>` / `put-override <env> <key> '<json>'` |
| Set credentials / domain | `put-m2m <env> [--creds m2m-plan]` / `set-domain <env> <domain>` |
| Preview / apply (apply is normally the pipeline) | `make plan ENV=<env>` / `make apply ENV=<env>` |

## Appendix C: Troubleshooting setup problems

| Symptom | Likely cause | Fix |
|---|---|---|
| `You must specify a region` / `Could not connect to the endpoint URL` | no default AWS region | `export AWS_REGION=<region>` or set it in the profile |
| `Unable to locate credentials` / `ExpiredToken` / `InvalidClientTokenId` | credentials not configured, expired (temporary keys), or deactivated | re-run `aws configure` (or refresh temporary keys); check `AWS_PROFILE`; `aws sts get-caller-identity` |
| `AccessDenied` on a secret, parameter or KMS key | missing operator policy | attach `operator_policy_arn` (Phase 3.2) |
| `ResourceNotFoundException` for a secret | bootstrap not applied, or value never stored | run Phase 3, then `put-m2m` / `set-domain` |
| `auth0/<env>/m2m must contain client_id` | credentials not stored | `put-m2m <env>` (and `--creds m2m-plan`) |
| Terraform: provider checksum mismatch on `init` | machine platform not in the lock file | `terraform providers lock -platform=<os_arch>` and commit |
| `Error acquiring the state lock` | another run (or a crashed one) holds the lock | wait; if stale, `terraform force-unlock <id>` after confirming nobody is running |
| `make smoke`: token fails (401/403) | wrong domain/client id/secret, or the M2M app is not authorized on the Management API | re-run `set-domain` (bare host) and `put-m2m`; authorize the app on **Auth0 Management API** |
| `make smoke`: `FAIL … 403` | M2M app lacks a scope | grant the scope named in the message |
| `make smoke`: `FAIL … 404` | feature not enabled on that tenant | enable it (or accept that the item cannot be promoted there) |
| `set-domain` says "not a bare domain" | you typed `https://…` or a trailing `/` | use just `dev.cic-demo-platform.auth0app.com` |
| Export: login or 403 from Auth0 | export M2M app lacks read permissions | grant more `read:*` scopes on the Management API |
| `make validate` fails on generated code | CLI-pinned provider differs from repo's | send output to maintainers (transform/version fix) |
| Apply: resource already exists (409) | fresh-tenant default not adopted | `make adopt ENV=<env>`, commit `imports.tf` |
| `gh_setup.sh`: reviewers not accepted | GitHub plan does not support environment reviewers | use a public repo or a paid plan |
| Pipeline: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | wrong `github_repo`, or job not in the right environment | re-apply `bootstrap/` with the correct `github_repo`; check environment names |

If something still fails, send the maintainers: the command, the full output, and for export problems `exports/dev/transform-report.txt`.
**Never paste secret values.**
