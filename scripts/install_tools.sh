#!/usr/bin/env bash
# Install the tools this project needs into YOUR HOME FOLDER: no Homebrew, no sudo, no admin rights.
# Pinned versions, checksums verified, only missing tools are installed (use --force to reinstall).
#
#   scripts/install_tools.sh                     install what is missing into ~/.local/bin
#   scripts/install_tools.sh --dry-run           show what would be installed
#   scripts/install_tools.sh --only aws,jq       just these (terraform, auth0, aws, gh, jq)
#   scripts/install_tools.sh --prefix DIR        install under DIR instead of ~/.local
#   scripts/install_tools.sh --force             reinstall even if present
#
# Supports macOS (Apple silicon / Intel) and Linux (x86_64 / arm64). git, make and python3 are NOT installed
# here: macOS has them via the Xcode Command Line Tools (`xcode-select --install`), Linux via the package manager.
set -euo pipefail

TF_VERSION=1.17.3
AUTH0_VERSION=1.40.0
GH_VERSION=2.97.0
JQ_VERSION=1.7.1

prefix="$HOME/.local"; only="terraform,auth0,aws,gh,jq"; force=0; dry=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix) prefix="$2"; shift 2 ;;
    --only) only="$2"; shift 2 ;;
    --force) force=1; shift ;;
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

bin="$prefix/bin"
os="$(uname -s)"; arch="$(uname -m)"
case "$os-$arch" in
  Darwin-arm64)  tf_os=darwin; tf_arch=arm64; a0_os=Darwin; a0_arch=arm64;  gh_os=macOS; gh_arch=arm64; jq_asset=jq-macos-arm64; aws_arch=x86_64 ;;
  Darwin-x86_64) tf_os=darwin; tf_arch=amd64; a0_os=Darwin; a0_arch=x86_64; gh_os=macOS; gh_arch=amd64; jq_asset=jq-macos-amd64; aws_arch=x86_64 ;;
  Linux-x86_64)  tf_os=linux;  tf_arch=amd64; a0_os=Linux;  a0_arch=x86_64; gh_os=linux; gh_arch=amd64; jq_asset=jq-linux-amd64; aws_arch=x86_64 ;;
  Linux-aarch64|Linux-arm64) tf_os=linux; tf_arch=arm64; a0_os=Linux; a0_arch=arm64; gh_os=linux; gh_arch=arm64; jq_asset=jq-linux-arm64; aws_arch=aarch64 ;;
  *) echo "unsupported platform: $os $arch" >&2; exit 1 ;;
esac

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }

# fetch URL FILE
fetch() { curl -fsSL --retry 3 -o "$2" "$1"; }

# verify FILE SUMSFILE NAME : fails unless SUMSFILE lists NAME with FILE's sha256
verify() {
  local want got
  want="$(sed 's/\*//' "$2" | awk -v n="$3" '$2==n {print $1}' | head -1)"
  [[ -n "$want" ]] || { echo "no checksum listed for $3" >&2; exit 1; }
  got="$(sha256 "$1")"
  [[ "$want" == "$got" ]] || { echo "CHECKSUM MISMATCH for $3 (expected $want, got $got)" >&2; exit 1; }
}

wanted() { [[ ",$only," == *",$1,"* ]]; }
present() { [[ $force -eq 0 ]] && { [[ -x "$bin/$1" ]] || command -v "$1" >/dev/null 2>&1; }; }

step() { # tool description installer-function
  wanted "$1" || return 0
  if present "$1"; then echo "skip     $1 (already installed: $(command -v "$1" 2>/dev/null || echo "$bin/$1"))"; return 0; fi
  if [[ $dry -eq 1 ]]; then echo "would install $1 -> $bin"; return 0; fi
  echo "install  $1 ..."
  mkdir -p "$bin"
  "$3"
  echo "done     $1"
}

install_terraform() {
  local f="terraform_${TF_VERSION}_${tf_os}_${tf_arch}.zip" b="https://releases.hashicorp.com/terraform/${TF_VERSION}"
  fetch "$b/$f" "$tmp/$f"; fetch "$b/terraform_${TF_VERSION}_SHA256SUMS" "$tmp/tf.sums"
  verify "$tmp/$f" "$tmp/tf.sums" "$f"
  unzip -o -q "$tmp/$f" -d "$tmp/tf"; install -m 755 "$tmp/tf/terraform" "$bin/terraform"
}

install_auth0() {
  local f="auth0-cli_${AUTH0_VERSION}_${a0_os}_${a0_arch}.tar.gz" b="https://github.com/auth0/auth0-cli/releases/download/v${AUTH0_VERSION}"
  fetch "$b/$f" "$tmp/$f"; fetch "$b/checksums.txt" "$tmp/a0.sums"
  verify "$tmp/$f" "$tmp/a0.sums" "$f"
  mkdir -p "$tmp/a0"; tar -xzf "$tmp/$f" -C "$tmp/a0" auth0; install -m 755 "$tmp/a0/auth0" "$bin/auth0"
}

install_gh() {
  local ext=tar.gz b="https://github.com/cli/cli/releases/download/v${GH_VERSION}"
  [[ "$gh_os" == macOS ]] && ext=zip
  local f="gh_${GH_VERSION}_${gh_os}_${gh_arch}.${ext}"
  fetch "$b/$f" "$tmp/$f"; fetch "$b/gh_${GH_VERSION}_checksums.txt" "$tmp/gh.sums"
  verify "$tmp/$f" "$tmp/gh.sums" "$f"
  mkdir -p "$tmp/gh"
  if [[ $ext == zip ]]; then unzip -o -q "$tmp/$f" -d "$tmp/gh"; else tar -xzf "$tmp/$f" -C "$tmp/gh"; fi
  install -m 755 "$(find "$tmp/gh" -type f -path '*/bin/gh' | head -1)" "$bin/gh"
}

install_jq() {
  local b="https://github.com/jqlang/jq/releases/download/jq-${JQ_VERSION}"
  fetch "$b/$jq_asset" "$tmp/$jq_asset"; fetch "$b/sha256sum.txt" "$tmp/jq.sums"
  verify "$tmp/$jq_asset" "$tmp/jq.sums" "$jq_asset"
  install -m 755 "$tmp/$jq_asset" "$bin/jq"
}

install_aws() {
  if [[ "$os" == Darwin ]]; then
    fetch "https://awscli.amazonaws.com/AWSCLIV2.pkg" "$tmp/AWSCLIV2.pkg"
    pkgutil --check-signature "$tmp/AWSCLIV2.pkg" | grep -q "AMZN Mobile LLC" \
      || { echo "AWS CLI package signature check failed (expected Amazon's developer ID)" >&2; exit 1; }
    pkgutil --expand-full "$tmp/AWSCLIV2.pkg" "$tmp/aws-pkg"      # unpack without installing (no admin needed)
    local src; src="$(find "$tmp/aws-pkg" -type d -name aws-cli -path '*Payload*' | head -1)"
    [[ -n "$src" && -x "$src/aws" ]] || { echo "unexpected AWS CLI package layout" >&2; exit 1; }
    rm -rf "$prefix/aws-cli"; cp -R "$src" "$prefix/aws-cli"
    ln -sf "$prefix/aws-cli/aws" "$bin/aws"; ln -sf "$prefix/aws-cli/aws_completer" "$bin/aws_completer"
  else
    fetch "https://awscli.amazonaws.com/awscli-exe-linux-${aws_arch}.zip" "$tmp/awscliv2.zip"
    unzip -o -q "$tmp/awscliv2.zip" -d "$tmp"
    "$tmp/aws/install" --install-dir "$prefix/aws-cli" --bin-dir "$bin" --update
  fi
}

for t in terraform auth0 aws gh jq; do
  case $t in
    terraform) step terraform "" install_terraform ;;
    auth0) step auth0 "" install_auth0 ;;
    aws) step aws "" install_aws ;;
    gh) step gh "" install_gh ;;
    jq) step jq "" install_jq ;;
  esac
done

echo
case ":$PATH:" in
  *":$bin:"*) echo "$bin is on your PATH." ;;
  *) echo "Add $bin to your PATH (then open a new terminal):"
     echo "  echo 'export PATH=\"$bin:\$PATH\"' >> ~/.zshrc     # or ~/.bashrc" ;;
esac
[[ $dry -eq 1 ]] || { echo; for t in terraform auth0 aws gh jq; do wanted "$t" && printf '%-10s %s\n' "$t" "$("$bin/$t" --version 2>&1 | head -1 || true)"; done; }
echo "Next: make doctor"
