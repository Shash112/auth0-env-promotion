#!/usr/bin/env bash
# One-time GitHub setup. GitHub stores NO secrets in this design (AWS does); it only needs:
#   - repo variables AWS_ACCOUNT_ID and AWS_REGION (used to build the OIDC role ARNs)
#   - environments sit / pre / prod that gate the APPLY jobs:
#       sit   no approval
#       pre   required reviewers, deploys from `main` only
#       prod  required reviewers, deploys from `main` only
#
# Usage:
#   scripts/gh_setup.sh --account-id 123456789012 --region eu-west-1 \
#       --pre-reviewers alice,bob --prod-reviewers carol,dave [--repo owner/repo] [--prevent-self-review]
#
# --prevent-self-review: the person who started a deployment cannot approve it (use for real projects; leave it off while
# a single person is testing the pipeline).
# Requires: gh (admin rights on the repo) and jq.
set -euo pipefail

repo=""; account=""; region=""; pre_rev=""; prod_rev=""; self_review=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) repo="$2"; shift 2 ;;
    --account-id) account="$2"; shift 2 ;;
    --region) region="$2"; shift 2 ;;
    --pre-reviewers) pre_rev="$2"; shift 2 ;;
    --prod-reviewers) prod_rev="$2"; shift 2 ;;
    --prevent-self-review) self_review=true; shift ;;
    *) echo "unknown arg $1" >&2; exit 2 ;;
  esac
done
command -v gh >/dev/null && command -v jq >/dev/null || { echo "gh and jq are required" >&2; exit 1; }
: "${account:?--account-id is required}" "${region:?--region is required}"
[[ -n "$pre_rev" && -n "$prod_rev" ]] || { echo "--pre-reviewers and --prod-reviewers are required: pre and prod must be gated" >&2; exit 2; }
[[ -n "$repo" ]] || repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)"

reviewer_json() { # "a,b" -> [{"type":"User","id":N},...]
  for u in ${1//,/ }; do gh api "users/$u" --jq '{type:"User",id:.id}'; done | jq -s .
}

gh variable set AWS_ACCOUNT_ID --repo "$repo" --body "$account"
gh variable set AWS_REGION --repo "$repo" --body "$region"

# sit: no reviewers
gh api -X PUT "repos/$repo/environments/sit" --input - <<<'{}' >/dev/null

for pair in "pre:$pre_rev" "prod:$prod_rev"; do
  env="${pair%%:*}"; rev="${pair#*:}"
  if ! gh api -X PUT "repos/$repo/environments/$env" --input - <<<"$(jq -n --argjson r "$(reviewer_json "$rev")" --argjson p "$self_review" \
      '{reviewers:$r, prevent_self_review:$p, deployment_branch_policy:{protected_branches:false, custom_branch_policies:true}}')" >/dev/null; then
    echo "ERROR: could not create environment '$env' with required reviewers. Required reviewers need a public repo or a paid GitHub plan;" >&2
    echo "       also check you have admin rights on $repo. Nothing after this point was configured." >&2
    exit 1
  fi
  gh api -X POST "repos/$repo/environments/$env/deployment-branches" -f name=main >/dev/null 2>&1 || true
done

echo "Configured $repo: variables AWS_ACCOUNT_ID, AWS_REGION; environments sit, pre (reviewers: $pre_rev), prod (reviewers: $prod_rev)."
[[ "$self_review" == false ]] && echo "NOTE: self-approval is allowed (fine for testing). Re-run with --prevent-self-review before real use." >&2
echo "Next: enable branch protection on main (require PR + the 'ci' checks)."
