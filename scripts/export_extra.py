#!/usr/bin/env python3
"""Export what `auth0 tf generate` cannot: Event Streams (and a warning if a Universal Login page template exists).

Reads the SOURCE tenant through the Management API and writes, next to the CLI's output:
    <out>/auth0_extra_generated.tf   resources in the same style the CLI produces
    <out>/auth0_extra_import.tf      matching import blocks
scripts/transform.py then treats them exactly like CLI output (secrets become lookups, URLs become overridable,
IDs become references). Needs AUTH0_DOMAIN / AUTH0_CLIENT_ID / AUTH0_CLIENT_SECRET (run through env_values.py exec).

Secrets (webhook tokens, passwords) are never returned by Auth0, so they are emitted as `null # sensitive`.
"""
import argparse, json, os, re, shutil, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netutil  # noqa: E402


def hcl_str(v):
    """HCL double-quoted string literal (escapes interpolation)."""
    return json.dumps(v, ensure_ascii=False).replace("${", "$${").replace("%{", "%%{")


def slug(name, taken):
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "event_stream"
    if s[0].isdigit():
        s = "es_" + s
    base, n = s, 2
    while s in taken:
        s, n = f"{base}_{n}", n + 1
    taken.add(s)
    return s


def event_stream_hcl(es, name):
    dest = es.get("destination", {})
    typ, cfg = dest.get("type", ""), dest.get("configuration", {}) or {}
    subs = [s["event_type"] if isinstance(s, dict) else s for s in es.get("subscriptions", [])]
    out = [f'resource "auth0_event_stream" "{name}" {{',
           f"  name             = {hcl_str(es['name'])}",
           f"  destination_type = {hcl_str(typ)}"]
    if es.get("status"):
        out.append(f"  status           = {hcl_str(es['status'])}")
    out.append("  subscriptions    = [" + ", ".join(hcl_str(s) for s in sorted(subs)) + "]")
    if typ == "webhook":
        out.append("  webhook_configuration {")
        out.append(f"    webhook_endpoint = {hcl_str(cfg.get('webhook_endpoint', ''))}")
        auth = cfg.get("webhook_authorization") or {}
        if auth.get("method"):
            out.append("    webhook_authorization {")
            out.append(f"      method = {hcl_str(auth['method'])}")
            if auth.get("username"):
                out.append(f"      username = {hcl_str(auth['username'])}")
            if auth.get("header_key"):
                out.append(f"      header_key = {hcl_str(auth['header_key'])}")
            secret_field = {"bearer": "token", "basic": "password"}.get(auth["method"], "header_value")
            out.append(f"      {secret_field} = null # sensitive")
            out.append("    }")
        out.append("  }")
    elif typ == "eventbridge":
        out.append("  eventbridge_configuration {")
        out.append(f"    aws_account_id = {hcl_str(cfg.get('aws_account_id', ''))}")
        out.append(f"    aws_region     = {hcl_str(cfg.get('aws_region', ''))}")
        out.append("  }")
    elif typ == "action":
        out.append("  action_configuration {")
        out.append(f"    action_id = {hcl_str(cfg.get('action_id', ''))}")
        out.append("  }")
    out.append("}")
    return "\n".join(out) + "\n"


def generate(streams):
    """-> (resources_hcl, import_hcl, names)"""
    taken, res, imp, names = set(), [], [], []
    for es in streams:
        n = slug(es["name"], taken)
        names.append(n)
        res.append(event_stream_hcl(es, n))
        imp.append(f'import {{\n  id = "{es["id"]}"\n  to = auth0_event_stream.{n}\n}}\n')
    return "\n".join(res), "\n".join(imp), names


def _call(method, url, headers=None, body=None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with netutil.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def fetch(domain, client_id, client_secret):
    base = f"https://{domain}"
    st, tok = _call("POST", f"{base}/oauth/token", {"Content-Type": "application/json"},
                    json.dumps({"grant_type": "client_credentials", "client_id": client_id,
                                "client_secret": client_secret, "audience": f"{base}/api/v2/"}).encode())
    if st != 200:
        sys.exit(f"could not get a Management API token ({st})")
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    streams, status = [], None
    st, data = _call("GET", f"{base}/api/v2/event-streams", h)
    status = st
    if st == 200 and isinstance(data, dict):
        streams = data.get("eventStreams", [])
    template = _call("GET", f"{base}/api/v2/branding/templates/universal-login", h)[0] == 200
    return streams, status, template


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        domain, cid, sec = (os.environ[k] for k in ("AUTH0_DOMAIN", "AUTH0_CLIENT_ID", "AUTH0_CLIENT_SECRET"))
    except KeyError as e:
        sys.exit(f"{e.args[0]} is not set")
    streams, status, has_template = fetch(domain, cid, sec)
    out = Path(a.out)
    gen_f, imp_f = out / "auth0_extra_generated.tf", out / "auth0_extra_import.tf"
    for f in (gen_f, imp_f):
        if f.exists():
            f.unlink()
    if status not in (200, 404):
        print(f"event streams: not exported (HTTP {status}; grant read:event_streams to the export app?)", file=sys.stderr)
    if streams:
        res, imp, names = generate(streams)
        gen_f.write_text("# Exported by scripts/export_extra.py (resources the Auth0 CLI exporter does not cover)\n\n" + res)
        imp_f.write_text(imp)
        if shutil.which("terraform"):          # keep `terraform fmt -check` (CI) happy
            subprocess.run(["terraform", "fmt", str(gen_f), str(imp_f)], check=False, stdout=subprocess.DEVNULL)
        print(f"event streams: exported {len(streams)} ({', '.join(names)})")
    else:
        print("event streams: none in the source tenant")
    if has_template:
        print("WARNING: the source tenant has a Universal Login page template, which is not exported yet "
              "(screen partials need it in the target).", file=sys.stderr)


if __name__ == "__main__":
    main()
