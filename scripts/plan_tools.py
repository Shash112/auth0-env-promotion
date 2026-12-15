#!/usr/bin/env python3
"""Plan tooling used by CI. Input is `terraform show -json <planfile>` output.

  plan_tools.py summary plan.json            markdown table of changes (no values)
  plan_tools.py hash    plan.json            sha256 identifying exactly what would change
  plan_tools.py policy  plan.json --env prod enforce config/policy.json; exit 1 on violation

`hash` lets the apply job prove that the plan it is about to run equals the one a
human reviewed, without ever storing a plan file (plans embed secret values).
"""
import argparse, fnmatch, hashlib, json, os, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def changes(plan):
    return [c for c in plan.get("resource_changes", []) if c["change"]["actions"] != ["no-op"]
            and c["change"]["actions"] != ["read"]]


def summary(plan):
    ch = changes(plan)
    if not ch:
        return "No changes. Tenant matches configuration.\n"
    counts = {}
    rows = []
    for c in sorted(ch, key=lambda c: c["address"]):
        act = "+".join(c["change"]["actions"])
        counts[act] = counts.get(act, 0) + 1
        rows.append(f"| `{c['address']}` | {act} |")
    head = ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))
    return f"**{head}**\n\n| Resource | Action |\n|---|---|\n" + "\n".join(rows) + "\n"


def plan_hash(plan):
    canon = [{"a": c["address"], "act": c["change"]["actions"],
              "b": c["change"].get("before"), "af": c["change"].get("after")} for c in changes(plan)]
    canon.sort(key=lambda x: x["a"])
    return hashlib.sha256(json.dumps(canon, sort_keys=True, default=str).encode()).hexdigest()


def policy(plan, env, cfg, allow_destroy):
    violations = []
    ignore = cfg.get("ignore_addresses", [])
    patterns = cfg.get("forbidden_patterns", {}).get(env, [])
    for c in changes(plan):
        addr, acts = c["address"], c["change"]["actions"]
        if any(fnmatch.fnmatchcase(addr, p) for p in ignore):
            continue
        if "delete" in acts and env in cfg.get("block_destroy_envs", []) and not allow_destroy:
            violations.append(f"DESTROY blocked in {env}: {addr} ({'+'.join(acts)}). "
                              f"Set ALLOW_DESTROY=true (workflow input) if intended.")
        after = json.dumps(c["change"].get("after"), default=str)
        for p in patterns:
            if p in after:
                violations.append(f"FORBIDDEN pattern {p!r} in {env}: {addr}")
    return violations


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["summary", "hash", "policy"])
    ap.add_argument("plan_json")
    ap.add_argument("--env")
    ap.add_argument("--policy", default=str(REPO / "config/policy.json"))
    a = ap.parse_args(argv)
    plan = json.loads(Path(a.plan_json).read_text())
    if a.cmd == "summary":
        print(summary(plan))
    elif a.cmd == "hash":
        print(plan_hash(plan))
    else:
        cfg = json.loads(Path(a.policy).read_text())
        v = policy(plan, a.env or "", cfg, os.environ.get("ALLOW_DESTROY", "").lower() == "true")
        for line in v:
            print(f"POLICY VIOLATION: {line}", file=sys.stderr)
        sys.exit(1 if v else 0)


if __name__ == "__main__":
    main()
