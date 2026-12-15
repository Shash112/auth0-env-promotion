#!/usr/bin/env bash
# Export the SOURCE tenant to exports/<name>/ with the Auth0 CLI, then transform it into code.
# Normally run as:   make export            (credentials come from AWS)
# which is:          python3 scripts/env_values.py exec dev --creds-only -- ./scripts/export.sh dev
#
# Expects AUTH0_DOMAIN / AUTH0_CLIENT_ID / AUTH0_CLIENT_SECRET of the source tenant in the
# environment. RESOURCES="auth0_client,auth0_role" limits the export scope.
set -euo pipefail

name="${1:?usage: export.sh <name-of-source-env>}"
: "${AUTH0_DOMAIN:?set AUTH0_DOMAIN to the SOURCE tenant}"
: "${AUTH0_CLIENT_ID:?set AUTH0_CLIENT_ID}"
: "${AUTH0_CLIENT_SECRET:?set AUTH0_CLIENT_SECRET}"

root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/exports/$name"
mkdir -p "$out"

auth0 login --domain "$AUTH0_DOMAIN" --client-id "$AUTH0_CLIENT_ID" --client-secret "$AUTH0_CLIENT_SECRET"

# The CLI plans over EVERY .tf file in its output folder. Remove files left by an earlier export (ours or the CLI's) so it
# only ever sees its own output; stale files make its internal `terraform plan` fail and no config is generated.
rm -f "$out/auth0_generated.tf" "$out/auth0_extra_generated.tf" "$out/auth0_extra_import.tf"

args=(--force --output-dir "$out")
[[ -n "${RESOURCES:-}" ]] && args+=(--resources "$RESOURCES")
auth0 tf generate "${args[@]}"

[[ -s "$out/auth0_generated.tf" ]] || { echo "ERROR: the Auth0 CLI did not generate auth0_generated.tf (see its messages above)." >&2; exit 1; }

# resources the CLI exporter does not cover (event streams); never fails the export if unavailable
python3 "$root/scripts/export_extra.py" --out "$out" || echo "WARNING: supplementary export failed; event streams not included" >&2

python3 "$root/scripts/transform.py" --export-dir "$out" --source-domain "$AUTH0_DOMAIN"
