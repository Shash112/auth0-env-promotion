#!/usr/bin/env python3
"""Generate Terraform import blocks for resources that ALREADY exist in a target tenant.

A brand-new Auth0 tenant is not empty: it ships with e.g. the
`Username-Password-Authentication` connection and a `Default App` client. Creating
those from config fails or duplicates them, so this script finds resources in the
target tenant whose name matches the configuration and writes
environments/<env>/imports.tf (import blocks). `make init` copies that file into
the root module; Terraform then adopts instead of creating.

  python3 scripts/env_values.py exec pre --creds m2m-plan --creds-only -- python3 scripts/adopt.py --env pre

Only exact, unambiguous matches are adopted. Import blocks for resources that are
already in state are harmless no-ops.
"""
import argparse, json, os, re, sys, urllib.parse, urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netutil  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MODULE_ADDR = "module.tenant_config"

# resource type -> (API path, list key or None, config attr, API match field, API id field, paging mode)
# paging: "page" = page/per_page, "checkpoint" = take/from, "none" = single response
TYPES = {
    "auth0_client": ("/api/v2/clients", None, "name", "name", "client_id", "page"),
    "auth0_connection": ("/api/v2/connections", "connections", "name", "name", "id", "checkpoint"),
    "auth0_resource_server": ("/api/v2/resource-servers", None, "identifier", "identifier", "id", "page"),
    "auth0_role": ("/api/v2/roles", None, "name", "name", "id", "page"),
    "auth0_organization": ("/api/v2/organizations", "organizations", "name", "name", "id", "checkpoint"),
    "auth0_action": ("/api/v2/actions/actions", "actions", "name", "name", "id", "page"),
    "auth0_log_stream": ("/api/v2/log-streams", None, "name", "name", "id", "none"),
    "auth0_event_stream": ("/api/v2/event-streams", "eventStreams", "name", "name", "id", "none"),
}


def config_names(module_dir):
    """{rtype: {resource_name: match_value}} from the generated module files."""
    found = {}
    for rtype, (_, _, attr, _, _, _) in TYPES.items():
        f = Path(module_dir) / f"{rtype}.tf"
        if not f.exists():
            continue
        text = f.read_text()
        for m in re.finditer(r'^resource\s+"%s"\s+"([\w-]+)"\s*\{(.*?)^\}' % rtype, text, re.S | re.M):
            am = re.search(r'^  %s\s*=\s*"([^"$]+)"' % attr, m.group(2), re.M)
            if am:
                found.setdefault(rtype, {})[m.group(1)] = am.group(1)
    return found


class Mgmt:
    def __init__(self, domain, client_id, client_secret):
        self.base = f"https://{domain}"
        body = json.dumps({"grant_type": "client_credentials", "client_id": client_id,
                           "client_secret": client_secret, "audience": f"{self.base}/api/v2/"}).encode()
        req = urllib.request.Request(f"{self.base}/oauth/token", body, {"Content-Type": "application/json"})
        self.token = json.load(netutil.urlopen(req, timeout=30))["access_token"]

    def get(self, path, params):
        url = f"{self.base}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}"})
        return json.load(netutil.urlopen(req, timeout=30))

    def connection_clients(self, connection_id):
        """IDs of the apps currently enabled on a connection."""
        out, nxt = [], None
        while True:
            data = self.get(f"/api/v2/connections/{connection_id}/clients", {"take": 100, **({"from": nxt} if nxt else {})})
            out += [c["client_id"] for c in data.get("clients", [])]
            nxt = data.get("next")
            if not nxt:
                return out

    def list_all(self, path, key, mode):
        items_of = lambda d: d.get(key, []) if key and isinstance(d, dict) else d
        if mode == "none":
            return items_of(self.get(path, {}))
        out, page, nxt = [], 0, None
        while True:
            if mode == "checkpoint":
                params = {"take": 100, **({"from": nxt} if nxt else {})}
            else:
                params = {"per_page": 100, "page": page}
            data = self.get(path, params)
            items = items_of(data)
            out += items
            if mode == "checkpoint":
                nxt = data.get("next") if isinstance(data, dict) else None
                if not nxt:
                    return out
            else:
                if len(items) < 100:
                    return out
                page += 1


def config_pairs(module_dir):
    """[(resource name, connection resource name, client resource name)] from auth0_connection_client.tf"""
    f = Path(module_dir) / "auth0_connection_client.tf"
    if not f.exists():
        return []
    return [(m.group(1), m.group(2), m.group(3)) for m in re.finditer(
        r'resource\s+"auth0_connection_client"\s+"([\w-]+)"\s*\{[^}]*?connection_id\s*=\s*auth0_connection\.([\w-]+)\.id'
        r'[^}]*?client_id\s*=\s*auth0_client\.([\w-]+)\.client_id', f.read_text(), re.S)]


def build_imports(config, fetch, pairs=(), fetch_enabled=None):
    """fetch(rtype) -> list of API objects. fetch_enabled(connection_id) -> enabled client ids.
    Returns (import_blocks_text, warnings)."""
    blocks, warns = [], []
    resolved = {}      # (rtype, resource name) -> target id, for unambiguous matches
    for rtype, names in sorted(config.items()):
        _, _, _, api_match, api_id, _ = TYPES[rtype]
        objs = fetch(rtype)
        for rname, value in sorted(names.items()):
            hits = [o for o in objs if o.get(api_match) == value]
            if len(hits) == 1:
                resolved[(rtype, rname)] = hits[0][api_id]
                blocks.append(f'import {{\n  to = {MODULE_ADDR}.{rtype}.{rname}\n  id = "{hits[0][api_id]}"\n}}\n')
            elif len(hits) > 1:
                warns.append(f"SKIP {rtype}.{rname}: {len(hits)} resources named {value!r} in target; import manually")
    # An app that is already enabled on a connection must be imported as a pair, otherwise creating the pair fails.
    for pname, conn, client in pairs if fetch_enabled else ():
        cid, kid = resolved.get(("auth0_connection", conn)), resolved.get(("auth0_client", client))
        if cid and kid and kid in fetch_enabled(cid):
            blocks.append(f'import {{\n  to = {MODULE_ADDR}.auth0_connection_client.{pname}\n  id = "{cid}::{kid}"\n}}\n')
    header = "# GENERATED by scripts/adopt.py - adopts resources that already exist in this tenant.\n\n"
    return header + "\n".join(blocks), warns


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", required=True)
    ap.add_argument("--module-dir", default=str(REPO / "modules/tenant_config"))
    a = ap.parse_args(argv)

    domain = os.environ.get("AUTH0_DOMAIN")
    for v in ("AUTH0_CLIENT_ID", "AUTH0_CLIENT_SECRET"):
        if not os.environ.get(v):
            sys.exit(f"{v} (target tenant M2M credentials) must be set")
    if not domain:
        sys.exit("AUTH0_DOMAIN must be set (run via: env_values.py exec <env> --creds-only -- ...)")

    api = Mgmt(domain, os.environ["AUTH0_CLIENT_ID"], os.environ["AUTH0_CLIENT_SECRET"])
    cache = {}

    def fetch(rtype):
        path, key, _, _, _, mode = TYPES[rtype]
        if rtype not in cache:
            cache[rtype] = api.list_all(path, key, mode)
        return cache[rtype]

    def enabled(connection_id):
        try:
            return api.connection_clients(connection_id)
        except Exception as e:           # endpoint unavailable: skip pair adoption, everything else still works
            print(f"WARN: cannot list apps of connection {connection_id}: {e}", file=sys.stderr)
            return []

    text, warns = build_imports(config_names(a.module_dir), fetch, config_pairs(a.module_dir), enabled)
    out = REPO / "environments" / a.env / "imports.tf"
    out.write_text(text)
    for w in warns:
        print(w, file=sys.stderr)
    print(f"wrote {out} ({text.count('import {')} imports)")


if __name__ == "__main__":
    main()
