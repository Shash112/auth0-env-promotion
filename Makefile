# Usage: make <target> ENV=sit|pre|prod        (CI uses the same scripts)
# Tenant domain, Auth0 credentials, secrets and overrides are fetched from AWS by
# scripts/env_values.py, so you need working AWS credentials (e.g. `aws configure`) with access to the environment.
ENV ?= sit
SRC ?= dev
WITH = python3 scripts/env_values.py exec $(ENV)

.PHONY: smoke tools doctor init validate fmt lint test check plan apply show export adopt

# Does this tenant's domain + M2M app work, and which Management API permissions are missing? (ENV may be dev)
# Dev (the source) has only one credential set (m2m); sit/pre/prod also have a plan set (m2m-plan).
SMOKE_CREDS ?= $(if $(filter dev,$(ENV)),m2m,m2m-plan)
smoke:
	python3 scripts/env_values.py exec $(ENV) --creds $(SMOKE_CREDS) --creds-only -- python3 scripts/smoke.py

# Install missing tools into ~/.local/bin without Homebrew or admin rights (ARGS=--dry-run to preview).
tools:
	./scripts/install_tools.sh $(ARGS)

# Is this machine ready? (tools, versions, placeholders). `make doctor ARGS=--aws` also checks AWS.
doctor:
	./scripts/doctor.sh $(ARGS)

# Per-environment state: backend.hcl supplies the S3 key. Per-env import blocks
# (environments/<env>/imports.tf, from `make adopt`) are copied into the root.
init:
	@rm -f env_imports.tf
	@if [ -f environments/$(ENV)/imports.tf ]; then cp environments/$(ENV)/imports.tf env_imports.tf; fi
	terraform init -reconfigure -input=false -backend-config=environments/$(ENV)/backend.hcl

# Offline check, no AWS or Auth0 access needed.
validate:
	terraform init -backend=false -input=false
	terraform validate

fmt:
	terraform fmt -recursive

lint:
	terraform fmt -check -recursive

test:
	python3 -m unittest discover -s tests -v

# Are all secrets/overrides for this environment present in AWS?
check:
	python3 scripts/env_values.py check $(ENV)

show:
	python3 scripts/env_values.py show $(ENV)

plan: init check
	$(WITH) --creds m2m-plan -- terraform plan -input=false -lock-timeout=5m -out=tfplan
	terraform show -json tfplan > plan.json
	python3 scripts/plan_tools.py policy plan.json --env $(ENV)

# Applies the plan from `make plan` only. Normally done by the pipeline, not by hand.
apply:
	$(WITH) --creds m2m -- terraform apply -input=false tfplan

# Export the SOURCE tenant (SRC) -> regenerate modules/tenant_config + config catalogs.
export:
	python3 scripts/env_values.py exec $(SRC) --creds-only -- ./scripts/export.sh $(SRC)

# Adopt resources that already exist in a new target tenant (writes environments/<env>/imports.tf).
adopt:
	python3 scripts/env_values.py exec $(ENV) --creds m2m-plan --creds-only -- python3 scripts/adopt.py --env $(ENV)
