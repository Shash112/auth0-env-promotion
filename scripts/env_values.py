#!/usr/bin/env python3
"""Tenant-specific values for each environment live in AWS. This tool reads and writes them.

Where things live (one AWS account, per-environment KMS key and IAM role):
  Secrets Manager  auth0/<env>/m2m              {"client_id": ..., "client_secret": ...}  (apply)
                   auth0/<env>/m2m-plan         same shape; may be a read-only Auth0 app   (plan)
                   auth0/<env>/tenant-secrets   {"<secret key>": "<value>", ...}
  SSM Parameter    /auth0/<env>/domain          tenant domain, e.g. acme-pre.eu.auth0.com or sit.cic-demo-platform.auth0app.com
                   /auth0/<env>/overrides       {"<override key>": <json value>, ...}

Commands
  exec <env> [--creds m2m|m2m-plan] [--creds-only] -- <cmd...>
        Fetch everything for <env> and run <cmd> with it in ITS environment only
        (AUTH0_*, TF_VAR_auth0_domain/environment/secrets/overrides). Nothing is written to disk.
  check <env> [--report FILE]     Compare config/*.catalog.* with what AWS holds. Exit 1 on errors.
  show <env>                      Key names, override values and domain (secret values never shown).
  put-secret <env> <key>          Set one tenant secret (hidden prompt, or stdin when piped).
  put-override <env> <key> <json> Set one override value.
  rm-secret <env> <key>           Remove one stale tenant secret.
  rm-override <env> <key>         Remove one stale override.
  put-m2m <env> [--creds m2m-plan]  Store the Auth0 M2M client id/secret (hidden prompt).
  set-domain <env> <domain>       Store the tenant domain.
"""
import argparse, getpass, json, os, subprocess, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class AwsError(RuntimeError):
    pass


def _aws(args, stdin=None):
    p = subprocess.run(["aws", *args], input=stdin, capture_output=True, text=True)
    if p.returncode != 0:
        raise AwsError(p.stderr.strip())
    return p.stdout


RUNNER = _aws  # tests replace this


def names(env, creds="m2m"):
    return {
        "m2m": f"auth0/{env}/{creds}",
        "secrets": f"auth0/{env}/tenant-secrets",
        "domain": f"/auth0/{env}/domain",
        "overrides": f"/auth0/{env}/overrides",
        "key": f"alias/auth0-{env}",
    }


# ---------------------------------------------------------------- AWS access
def get_secret(secret_id, default=None):
    try:
        return RUNNER(["secretsmanager", "get-secret-value", "--secret-id", secret_id,
                       "--query", "SecretString", "--output", "text"]).rstrip("\n")
    except AwsError as e:
        if default is not None and "ResourceNotFoundException" in str(e):
            return default  # container exists but no value stored yet
        raise


def get_param(name, default=None):
    try:
        return RUNNER(["ssm", "get-parameter", "--name", name, "--with-decryption",
                       "--query", "Parameter.Value", "--output", "text"]).rstrip("\n")
    except AwsError as e:
        if default is not None and "ParameterNotFound" in str(e):
            return default
        raise


def put_secret(secret_id, obj):
    RUNNER(["secretsmanager", "put-secret-value", "--secret-id", secret_id,
            "--secret-string", "file:///dev/stdin"], stdin=json.dumps(obj))


def put_param(name, value, key_id=None, secure=True):
    args = ["ssm", "put-parameter", "--name", name, "--overwrite", "--value", value]
    args += ["--type", "SecureString", "--tier", "Advanced", "--key-id", key_id] if secure \
        else ["--type", "String"]
    RUNNER(args)


def load_json(text, what):
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError:
        raise SystemExit(f"{what} in AWS is not valid JSON")
    if not isinstance(data, dict):
        raise SystemExit(f"{what} in AWS must be a JSON object")
    return data


# ---------------------------------------------------------------- catalogs and rules
def catalogs():
    sc = REPO / "config/secrets.catalog.json"
    oc = REPO / "config/overrides.catalog.json"
    secrets = json.loads(sc.read_text()).get("keys", []) if sc.exists() else []
    overrides = json.loads(oc.read_text()).get("overrides", {}) if oc.exists() else {}
    return secrets, overrides


def read_list(path):
    if not path.exists():
        return []
    out = [l.split("#")[0].strip() for l in path.read_text().splitlines()]
    return [l for l in out if l]


def analyze(secret_keys, override_keys, have_secrets, have_overrides, ignore, accept):
    return {
        "missing_secrets": sorted(set(secret_keys) - set(have_secrets) - set(ignore)),
        "unknown_secrets": sorted(set(have_secrets) - set(secret_keys)),
        "unset_overrides": sorted(set(override_keys) - set(have_overrides) - set(accept)),
        "unknown_overrides": sorted(set(have_overrides) - set(override_keys)),
    }


def is_strict(env):
    pol = REPO / "config/policy.json"
    return env in (json.loads(pol.read_text()).get("strict_envs", []) if pol.exists() else [])


def report_markdown(env, r, strict):
    sev = "ERROR" if strict else "warning"
    lines = [f"**Value gaps for `{env}`** ({'blocking' if strict else 'non-blocking'} here)", ""]
    sections = [
        ("missing_secrets", f"{sev}: secrets missing from `auth0/{env}/tenant-secrets` "
                            f"(set with `env_values.py put-secret {env} <key>` or list in `environments/{env}/secrets.ignore`)"),
        ("unset_overrides", f"{sev}: overrides not set in `/auth0/{env}/overrides`; the Dev value would be used "
                            f"(set with `put-override`, or accept in `environments/{env}/overrides.accept`)"),
        ("unknown_secrets", "ERROR: secret keys in AWS that the config no longer uses (stale or typo)"),
        ("unknown_overrides", "ERROR: override keys in AWS that the config no longer uses (stale or typo)"),
    ]
    clean = True
    for k, title in sections:
        if r[k]:
            clean = False
            lines += [title, ""] + [f"- `{x}`" for x in r[k]] + [""]
    if clean:
        lines.append("All required values are present.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- commands
def cmd_check(a):
    sk, ov = catalogs()
    have_s = load_json(get_secret(names(a.env)["secrets"], "{}"), "tenant-secrets")
    have_o = load_json(get_param(names(a.env)["overrides"], "{}"), "overrides")
    envdir = REPO / "environments" / a.env
    r = analyze(sk, ov.keys(), have_s, have_o, read_list(envdir / "secrets.ignore"),
                read_list(envdir / "overrides.accept"))
    strict = is_strict(a.env)
    md = report_markdown(a.env, r, strict)
    if a.report:
        Path(a.report).write_text(md)
    print(md)
    blocking = r["unknown_secrets"] or r["unknown_overrides"] or \
        (strict and (r["missing_secrets"] or r["unset_overrides"]))
    return 1 if blocking else 0


def mask(value):
    """Ask GitHub Actions to redact a value from logs."""
    if os.environ.get("GITHUB_ACTIONS") and isinstance(value, str):
        for line in value.splitlines():
            if len(line.strip()) >= 6:
                print(f"::add-mask::{line.strip()}", flush=True)


def build_env(env, creds, creds_only, base=None):
    n = names(env, creds)
    m2m = load_json(get_secret(n["m2m"]), f"{n['m2m']}")
    for k in ("client_id", "client_secret"):
        if not m2m.get(k):
            raise SystemExit(f"{n['m2m']} must contain {k}; set it with put-m2m")
    domain = get_param(n["domain"])
    out = dict(base if base is not None else os.environ)
    out.update(AUTH0_DOMAIN=domain, AUTH0_CLIENT_ID=m2m["client_id"], AUTH0_CLIENT_SECRET=m2m["client_secret"])
    mask(m2m["client_secret"])
    if not creds_only:
        secrets = load_json(get_secret(n["secrets"], "{}"), "tenant-secrets")
        overrides = load_json(get_param(n["overrides"], "{}"), "overrides")
        for v in secrets.values():
            mask(str(v))
        out.update(TF_VAR_environment=env, TF_VAR_auth0_domain=domain,
                   TF_VAR_secrets=json.dumps(secrets), TF_VAR_overrides=json.dumps(overrides))
    return out


def cmd_exec(a):
    if not a.cmd:
        raise SystemExit("usage: env_values.py exec <env> -- <command...>")
    env = build_env(a.env, a.creds, a.creds_only)
    os.execvpe(a.cmd[0], a.cmd, env)


def cmd_show(a):
    n = names(a.env)
    print(f"domain: {get_param(n['domain'], '(not set)')}")
    ov = load_json(get_param(n["overrides"], "{}"), "overrides")
    print(f"overrides ({len(ov)}):")
    for k, v in sorted(ov.items()):
        print(f"  {k} = {json.dumps(v)}")
    sec = load_json(get_secret(n["secrets"], "{}"), "tenant-secrets")
    print(f"secrets ({len(sec)}), names only:")
    for k in sorted(sec):
        print(f"  {k}")


def read_hidden(prompt):
    return getpass.getpass(prompt) if sys.stdin.isatty() else sys.stdin.read().rstrip("\n")


def cmd_put_secret(a):
    sk, _ = catalogs()
    if a.key not in sk and not a.force:
        raise SystemExit(f"{a.key!r} is not in config/secrets.catalog.json (typo? use --force to override)")
    n = names(a.env)
    cur = load_json(get_secret(n["secrets"], "{}"), "tenant-secrets")
    cur[a.key] = read_hidden(f"value for {a.key} in {a.env}: ")
    put_secret(n["secrets"], cur)
    print(f"stored {a.key} for {a.env} ({len(cur)} secrets total)")


def cmd_put_override(a):
    _, ov = catalogs()
    if a.key not in ov and not a.force:
        raise SystemExit(f"{a.key!r} is not in config/overrides.catalog.json (typo? use --force to override)")
    try:
        value = json.loads(a.value)
    except json.JSONDecodeError:
        raise SystemExit("value must be JSON, e.g. '[\"https://app.example.com/cb\"]' or '\"text\"'")
    n = names(a.env)
    cur = load_json(get_param(n["overrides"], "{}"), "overrides")
    cur[a.key] = value
    put_param(n["overrides"], json.dumps(cur), key_id=n["key"])
    print(f"stored {a.key} for {a.env} ({len(cur)} overrides total)")


def cmd_rm_secret(a):
    n = names(a.env)
    cur = load_json(get_secret(n["secrets"], "{}"), "tenant-secrets")
    if a.key not in cur:
        raise SystemExit(f"{a.key!r} is not stored for {a.env}; nothing removed")
    del cur[a.key]
    put_secret(n["secrets"], cur)
    print(f"removed {a.key} from {a.env} ({len(cur)} secrets left)")


def cmd_rm_override(a):
    n = names(a.env)
    cur = load_json(get_param(n["overrides"], "{}"), "overrides")
    if a.key not in cur:
        raise SystemExit(f"{a.key!r} is not stored for {a.env}; nothing removed")
    del cur[a.key]
    put_param(n["overrides"], json.dumps(cur), key_id=n["key"])
    print(f"removed {a.key} from {a.env} ({len(cur)} overrides left)")


def cmd_put_m2m(a):
    cid = input("Auth0 M2M client_id: ") if sys.stdin.isatty() else input()
    sec = read_hidden("Auth0 M2M client_secret: ")
    target = names(a.env, a.creds)["m2m"]
    try:
        put_secret(target, {"client_id": cid.strip(), "client_secret": sec})
    except AwsError as e:
        if "ResourceNotFoundException" in str(e) and a.creds == "m2m-plan":
            raise SystemExit(f"{target} does not exist: the plan credential set exists only for the target environments "
                             f"(sit, pre, prod). {a.env} uses just `put-m2m {a.env}` (no --creds). Nothing was stored.")
        raise
    print(f"stored {target}")


def cmd_set_domain(a):
    d = a.domain.strip()
    if "://" in d or "/" in d or " " in d or "." not in d:
        raise SystemExit(f"{a.domain!r} is not a bare domain. Use e.g. dev.cic-demo-platform.auth0app.com "
                         "(no https://, no trailing slash)")
    a.domain = d
    put_param(names(a.env)["domain"], a.domain, secure=False)
    print(f"stored domain for {a.env}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="c", required=True)

    p = sp.add_parser("exec")
    p.add_argument("env")
    p.add_argument("--creds", default="m2m", choices=["m2m", "m2m-plan"])
    p.add_argument("--creds-only", action="store_true")
    p.set_defaults(f=cmd_exec)

    p = sp.add_parser("check"); p.add_argument("env"); p.add_argument("--report"); p.set_defaults(f=cmd_check)
    p = sp.add_parser("show"); p.add_argument("env"); p.set_defaults(f=cmd_show)

    p = sp.add_parser("put-secret"); p.add_argument("env"); p.add_argument("key")
    p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_put_secret)

    p = sp.add_parser("put-override"); p.add_argument("env"); p.add_argument("key"); p.add_argument("value")
    p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_put_override)

    p = sp.add_parser("rm-secret"); p.add_argument("env"); p.add_argument("key"); p.set_defaults(f=cmd_rm_secret)
    p = sp.add_parser("rm-override"); p.add_argument("env"); p.add_argument("key"); p.set_defaults(f=cmd_rm_override)

    p = sp.add_parser("put-m2m"); p.add_argument("env")
    p.add_argument("--creds", default="m2m", choices=["m2m", "m2m-plan"]); p.set_defaults(f=cmd_put_m2m)

    p = sp.add_parser("set-domain"); p.add_argument("env"); p.add_argument("domain"); p.set_defaults(f=cmd_set_domain)

    # Everything after the first "--" is the command to run; split it off BEFORE argparse sees it
    # (argparse's REMAINDER would otherwise swallow options such as --creds that come before the "--").
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.cmd = cmd
    try:
        return a.f(a) or 0
    except AwsError as e:
        print(f"AWS error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
