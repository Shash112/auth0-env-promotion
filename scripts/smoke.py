#!/usr/bin/env python3
"""Smoke test an Auth0 tenant's connection details: domain, M2M credentials and Management API permissions.

Run it with the environment's credentials injected from AWS (nothing is printed except status codes):
    python3 scripts/env_values.py exec <env> --creds m2m-plan --creds-only -- python3 scripts/smoke.py
or `make smoke ENV=<env>`. It needs AUTH0_DOMAIN / AUTH0_CLIENT_ID / AUTH0_CLIENT_SECRET in the environment.

Exit 0 only if a token is issued and every probed read endpoint answers 200. A 403 names the missing scope
(grant it to the M2M app on the Auth0 Management API). Works with any Auth0 domain, e.g. acme.eu.auth0.com or a
private-instance / demo-platform domain such as dev.cic-demo-platform.auth0app.com.
"""
import json, os, sys, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netutil  # noqa: E402

# (what, path+query). Read-only probes covering the resource types this project manages.
PROBES = [
    ("tenant settings", "/api/v2/tenants/settings"),
    ("applications", "/api/v2/clients?per_page=1&fields=client_id"),
    ("APIs", "/api/v2/resource-servers?per_page=1"),
    ("connections", "/api/v2/connections?per_page=1&fields=id"),
    ("actions", "/api/v2/actions/actions?per_page=1"),
    ("forms", "/api/v2/forms?per_page=1"),
    ("log streams", "/api/v2/log-streams"),
    ("email provider", "/api/v2/emails/provider?fields=name"),
    ("email templates", "/api/v2/email-templates/verify_email"),
    ("branding", "/api/v2/branding"),
    ("prompts", "/api/v2/prompts"),
    ("custom domains", "/api/v2/custom-domains"),
    ("roles", "/api/v2/roles?per_page=1"),
    ("event streams", "/api/v2/event-streams"),
]


# A 404 here is normal (nothing customised yet), not a missing feature.
ALLOW_404 = {
    "email templates": "template not customised yet (normal)",
    "email provider": "no email provider configured yet (normal on a fresh tenant)",
}


def http(method, url, headers=None, body=None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with netutil.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        msg = str(e.reason)
        if "CERTIFICATE_VERIFY_FAILED" in msg:
            msg += " (Python has no CA bundle: set SSL_CERT_FILE=/etc/ssl/cert.pem)"
        return 0, msg.encode()


def run(domain, client_id, client_secret, fetch=http):
    base = f"https://{domain}"
    body = json.dumps({"grant_type": "client_credentials", "client_id": client_id,
                       "client_secret": client_secret, "audience": f"{base}/api/v2/"}).encode()
    code, raw = fetch("POST", f"{base}/oauth/token", {"Content-Type": "application/json"}, body)
    if code != 200:
        why = ""
        try:
            why = json.loads(raw).get("error_description", "")
        except Exception:
            why = raw[:120].decode(errors="replace")
        return [("token", code, why or "could not get a token")], False
    token = json.loads(raw)["access_token"]
    results = [("token", 200, "issued")]
    ok = True
    for name, path in PROBES:
        code, raw = fetch("GET", base + path, {"Authorization": f"Bearer {token}"})
        note = ""
        if code == 403:
            try:
                note = json.loads(raw).get("message", "")
            except Exception:
                note = "insufficient scope"
        elif code == 404 and name in ALLOW_404:
            note = ALLOW_404[name]
        elif code == 404:
            note = "not available on this tenant (feature or plan)"
        elif code != 200:
            note = raw[:100].decode(errors="replace") if isinstance(raw, bytes) else ""
        results.append((name, code, note))
        ok = ok and (code == 200 or (code == 404 and name in ALLOW_404))
    return results, ok


def main():
    try:
        domain, cid, sec = (os.environ[k] for k in ("AUTH0_DOMAIN", "AUTH0_CLIENT_ID", "AUTH0_CLIENT_SECRET"))
    except KeyError as e:
        sys.exit(f"{e.args[0]} is not set (run via: make smoke ENV=<env>)")
    print(f"Tenant: {domain}")
    results, ok = run(domain, cid, sec)
    for name, code, note in results:
        good = code == 200 or (code == 404 and name in ALLOW_404)
        print(f"  {'OK  ' if good else 'FAIL'} {name:<16} HTTP {code} {note}")
    print("\nAll probes passed." if ok else
          "\nSome probes failed. 403 = grant the named scope to the M2M app; 404 = feature not on this tenant (compare with Dev).")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
