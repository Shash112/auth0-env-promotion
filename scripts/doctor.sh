#!/usr/bin/env bash
# Check this machine is ready to work with the repo. Safe to run any time; changes nothing.
#   scripts/doctor.sh            tools, versions, repo placeholders
#   scripts/doctor.sh --aws      also checks the AWS login and, if bootstrapped, the dev values
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
ok()   { printf '  \033[32mOK\033[0m      %s\n' "$*"; }
bad()  { printf '  \033[31mMISSING\033[0m %s\n' "$*"; fail=1; }
warn() { printf '  \033[33mWARN\033[0m    %s\n' "$*"; }

ver_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -1)" = "$2" ]; }  # ver_ge have need

echo "Tools"
for t in git make jq python3 terraform auth0 aws gh; do
  if command -v "$t" >/dev/null; then
    case $t in
      terraform) v=$(terraform version | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
                 ver_ge "$v" 1.5.0 && ok "terraform $v (CI pins 1.17.3)" || bad "terraform $v is older than 1.5.0" ;;
      python3)   v=$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')
                 ver_ge "$v" 3.10 && ok "python3 $v" || bad "python3 $v is older than 3.10" ;;
      auth0)     v=$(auth0 --version 2>&1 | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
                 ok "auth0 CLI $v (CI pins 1.40.0)" ;;
      aws)       v=$(aws --version 2>&1 | sed 's#aws-cli/\([0-9.]*\).*#\1#')
                 case $v in 2.*) ok "aws CLI $v" ;; *) bad "aws CLI v2 required (found $v)" ;; esac ;;
      *)         ok "$t" ;;
    esac
  else
    bad "$t is not installed (run scripts/install_tools.sh, no admin needed; see docs/SETUP.md Phase 1)"
  fi
done

echo "Repository"
[ -d .git ] && ok "git repository" || warn "not a git repository yet (git init, or git clone the project)"
if grep -rq "CHANGE-ME" environments/*/backend.hcl .github/CODEOWNERS 2>/dev/null; then
  warn "CHANGE-ME placeholders remain in: $(grep -rl 'CHANGE-ME' environments/*/backend.hcl .github/CODEOWNERS 2>/dev/null | tr '\n' ' ')"
else
  ok "no CHANGE-ME placeholders left"
fi
python3 -m unittest discover -s tests >/dev/null 2>&1 && ok "unit tests pass" || bad "unit tests fail (run: make test)"

if [ "${1:-}" = "--aws" ]; then
  echo "AWS"
  if id=$(aws sts get-caller-identity --query Arn --output text 2>/dev/null); then
    ok "logged in as $id"
    if python3 scripts/env_values.py show dev >/dev/null 2>&1; then ok "dev values readable (bootstrap + set-domain done)"
    else warn "dev values not readable yet (bootstrap not applied, or no permission/values)"; fi
  else
    bad "no working AWS credentials (run: aws configure; then check: aws sts get-caller-identity)"
  fi
fi

echo
[ $fail -eq 0 ] && echo "Ready." || { echo "Fix the MISSING items above."; exit 1; }
