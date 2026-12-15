import json, shutil, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import adopt, env_values, export_extra, netutil, plan_tools, smoke, transform  # noqa: E402

FIX = ROOT / "tests/fixtures"


class TransformTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        (cls.tmp / "exp").mkdir()
        # fixtures carry a .txt suffix so `terraform fmt -check` ignores their raw formatting
        for f in FIX.glob("auth0_*.tf.txt"):
            shutil.copy(f, cls.tmp / "exp" / f.name[:-4])
        # Fixed test config (only the env-specific attribute list is taken from the project) so project-level
        # skip/not-applicable lists, which are tenant-specific, cannot change what these tests assert.
        proj = json.loads((ROOT / "config/transform.json").read_text())
        cls.cfg = cls.tmp / "transform.json"
        cls.cfg.write_text(json.dumps({"env_attrs": proj["env_attrs"]}))
        transform.main(["--export-dir", str(cls.tmp / "exp"), "--module-dir", str(cls.tmp / "mod"),
                        "--catalog-dir", str(cls.tmp / "cat"), "--config", str(cls.cfg),
                        "--source-domain", "src-tenant.us.auth0.com"])
        cls.mod = cls.tmp / "mod"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, name):
        return (self.mod / name).read_text()

    def test_client_id_literal_dropped_and_ids_become_references(self):
        self.assertNotIn("AbCdEfGhIjKlMnOp12345", self.read("auth0_client.tf"))
        cc = self.read("auth0_connection_client.tf")
        self.assertIn('resource "auth0_connection_client" "google_web_app"', cc)
        self.assertIn("auth0_connection.google.id", cc)
        self.assertIn("auth0_client.web_app.client_id", cc)
        self.assertFalse((self.mod / "auth0_connection_clients.tf").exists())      # authoritative list is never emitted
        self.assertIn("auth0_client.web_app.client_id", self.read("auth0_client_grant.tf"))

    def test_source_domain_parameterised(self):
        c = self.read("auth0_client.tf")
        self.assertNotIn("src-tenant", c)
        self.assertIn("${var.tenant_domain}", c)

    def test_secrets_wrapped_with_stable_keys(self):
        self.assertIn('try(var.secrets["auth0_connection.google.options.client_secret"], null)',
                      self.read("auth0_connection.tf"))
        a = self.read("auth0_action.tf")
        self.assertIn('secrets[API_KEY].value', a)
        self.assertIn('secrets[OTHER].value', a)
        self.assertNotIn("# sensitive", "".join(p.read_text() for p in self.mod.glob("*.tf")))
        keys = json.loads((self.tmp / "cat/secrets.catalog.json").read_text())["keys"]
        self.assertEqual(len(keys), 4)

    def test_env_specific_attrs_get_override_hooks_with_source_default(self):
        c = self.read("auth0_client.tf")
        self.assertIn('try(var.overrides["auth0_client.web_app.callbacks"], [', c)
        self.assertIn('try(var.overrides["auth0_client.web_app.allowed_logout_urls"], [', c)
        self.assertIn('try(var.overrides["auth0_connection.google.options.client_id"], "dev-google-id")',
                      self.read("auth0_connection.tf"))

    def test_overrides_catalog_holds_dev_values_as_json(self):
        cat = json.loads((self.tmp / "cat/overrides.catalog.json").read_text())["overrides"]
        self.assertEqual(cat["auth0_connection.google.options.client_id"], "dev-google-id")
        self.assertEqual(cat["auth0_client.web_app.allowed_logout_urls"],
                         ["http://localhost:3000", "https://app.example.com"])

    def test_import_blocks_with_id_before_to_are_understood(self):
        # The real Auth0 CLI emits `id` first and `to` second.
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        shutil.copy(FIX / "auth0_generated.tf.txt", tmp / "exp/auth0_generated.tf")
        swapped = "\n".join(
            f'import {{\n  id = "{i}"\n  to = {t}\n}}\n'
            for t, i in [("auth0_client.web_app", "AbCdEfGhIjKlMnOp12345"), ("auth0_connection.google", "con_1234567890abcdef")])
        (tmp / "exp/auth0_import.tf").write_text(swapped)
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(self.cfg), "--source-domain", "src-tenant.us.auth0.com"])
        self.assertIn("auth0_connection.google.id", (tmp / "mod/auth0_connection_client.tf").read_text())
        shutil.rmtree(tmp, ignore_errors=True)

    def test_skipped_tooling_apps_and_their_dependents_are_not_promoted(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        (tmp / "exp/auth0_import.tf").write_text(
            'import {\n  id = "TOOLCLIENT123456"\n  to = auth0_client.terraform_export\n}\n'
            'import {\n  id = "KEEPCLIENT1234567"\n  to = auth0_client.keep_app\n}\n'
            'import {\n  id = "con_abcdef1234567890"\n  to = auth0_connection.db\n}\n')
        (tmp / "exp/auth0_generated.tf").write_text(
            'resource "auth0_client" "terraform_export" {\n  name = "terraform-export"\n}\n'
            'resource "auth0_client" "keep_app" {\n  name = "Keep"\n}\n'
            'resource "auth0_client_credentials" "keep_app" {\n  client_id = "KEEPCLIENT1234567"\n}\n'
            'resource "auth0_client_grant" "tool_grant" {\n  client_id = "TOOLCLIENT123456"\n  audience = "https://x/api/v2/"\n}\n'
            'resource "auth0_client_grant" "keep_grant" {\n  client_id = "KEEPCLIENT1234567"\n  audience = "https://api.test"\n}\n'
            'resource "auth0_connection_clients" "db" {\n  connection_id = "con_abcdef1234567890"\n'
            '  enabled_clients = ["TOOLCLIENT123456", "KEEPCLIENT1234567"]\n}\n'
            'resource "auth0_connection" "db" {\n  name = "db"\n  strategy = "auth0"\n}\n')
        cfg = tmp / "t.json"
        cfg.write_text(json.dumps({"skip_types": ["auth0_client_credentials"],
                                   "skip_names": {"auth0_client": ["terraform-export"]}}))
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(cfg)])
        mod = tmp / "mod"
        self.assertNotIn("terraform_export", "".join(p.read_text() for p in mod.glob("*.tf")))   # app + grant gone
        self.assertFalse((mod / "auth0_client_credentials.tf").exists())                           # secrets never promoted
        grants = (mod / "auth0_client_grant.tf").read_text()
        self.assertIn("keep_grant", grants)
        self.assertNotIn("tool_grant", grants)
        cc = (mod / "auth0_connection_client.tf").read_text()
        self.assertIn("auth0_client.keep_app.client_id", cc)                                       # list trimmed, not dropped
        self.assertNotIn("terraform_export", cc)                                                   # skipped app not enabled
        report = (tmp / "exp/transform-report.txt").read_text()
        self.assertIn("SKIPPED    auth0_client.terraform_export", report)
        self.assertIn("DROPPED    auth0_client_grant.tool_grant", report)
        shutil.rmtree(tmp, ignore_errors=True)

    def test_write_only_and_not_applicable_secrets_are_omitted_but_logged(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        (tmp / "exp/auth0_generated.tf").write_text(
            'resource "auth0_log_stream" "hook" {\n  name = "Hook"\n  type = "http"\n  sink {\n'
            '    http_authorization = null # sensitive\n    splunk_token       = null # sensitive\n'
            '    datadog_api_key_wo = null # sensitive\n  }\n}\n')
        cfg = tmp / "t.json"
        cfg.write_text(json.dumps({"secrets_not_applicable": ["auth0_log_stream.*:sink.splunk_token"]}))
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(cfg)])
        code = (tmp / "mod/auth0_log_stream.tf").read_text()
        self.assertIn('var.secrets["auth0_log_stream.hook.sink.http_authorization"]', code)   # real secret kept
        self.assertNotIn("splunk_token", code)                                                 # not applicable: omitted
        self.assertNotIn("_wo", code)                                                          # write-only twin: omitted
        self.assertEqual(json.loads((tmp / "cat/secrets.catalog.json").read_text())["keys"],
                         ["auth0_log_stream.hook.sink.http_authorization"])
        self.assertIn("NOT-APPLICABLE auth0_log_stream.hook.sink.splunk_token", (tmp / "exp/transform-report.txt").read_text())
        shutil.rmtree(tmp, ignore_errors=True)

    def test_bound_actions_are_deployed_but_unbound_ones_are_left_alone(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        (tmp / "exp/auth0_import.tf").write_text('import {\n  id = "11111111-2222-3333-4444-555555555555"\n  to = auth0_action.bound\n}\n')
        (tmp / "exp/auth0_generated.tf").write_text(
            'resource "auth0_action" "bound" {\n  deploy = null\n  name = "Bound"\n}\n'
            'resource "auth0_action" "draft" {\n  deploy = null\n  name = "Draft"\n}\n'
            'resource "auth0_trigger_actions" "post_login" {\n  trigger = "post-login"\n  actions {\n'
            '    display_name = "Bound"\n    id = "11111111-2222-3333-4444-555555555555"\n  }\n}\n')
        cfg = tmp / "t.json"; cfg.write_text("{}")
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(cfg)])
        code = (tmp / "mod/auth0_action.tf").read_text()
        bound_block = code.split('resource "auth0_action" "draft"')[0]
        draft_block = code.split('resource "auth0_action" "draft"')[1]
        self.assertIn("deploy = true", bound_block.replace("  ", " "))
        self.assertIn("deploy = null", draft_block.replace("  ", " "))
        shutil.rmtree(tmp, ignore_errors=True)

    def _run(self, generated, imports="", cfg=None):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        (tmp / "exp/auth0_generated.tf").write_text(generated)
        (tmp / "exp/auth0_import.tf").write_text(imports)
        (tmp / "t.json").write_text(json.dumps(cfg or {}))
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(tmp / "t.json")])
        return tmp

    def test_values_the_api_rejects_are_omitted(self):
        tmp = self._run(
            'resource "auth0_client_grant" "g" {\n  audience = "https://a"\n  authorization_details_types = []\n  subject_type = "client"\n}\n'
            'resource "auth0_resource_server" "api" {\n  identifier = "https://a"\n  consent_policy = "null"\n  name = "A"\n'
            '  authorization_details {\n    disable = true\n  }\n'
            '  proof_of_possession {\n    disable = true\n    required = false\n  }\n'
            '  subject_type_authorization {\n    client {\n      policy = "require_client_grant"\n    }\n  }\n}\n',
            cfg={"omit_attrs": [{"match": "auth0_client_grant.*:authorization_details_types", "when": ["[]"]},
                                {"match": "auth0_resource_server.*:consent_policy", "when": ['"null"']}],
                 "omit_default_blocks": ["auth0_resource_server.*:authorization_details",
                                         "auth0_resource_server.*:proof_of_possession"]})
        grant = (tmp / "mod/auth0_client_grant.tf").read_text()
        api = (tmp / "mod/auth0_resource_server.tf").read_text()
        self.assertNotIn("authorization_details_types", grant)
        self.assertIn('subject_type = "client"', grant.replace("  ", " "))
        self.assertNotIn("consent_policy", api)
        self.assertNotIn("authorization_details", api)
        self.assertNotIn("proof_of_possession", api)
        self.assertIn("subject_type_authorization", api)             # a block with real content is kept
        shutil.rmtree(tmp, ignore_errors=True)

    def test_empty_screen_partials_are_skipped_and_real_ones_wait_for_branding(self):
        tmp = self._run(
            'resource "auth0_branding" "branding" {\n  logo_url = null\n}\n'
            'resource "auth0_prompt_screen_partial" "empty" {\n  prompt_type = "login"\n  screen_name = "login"\n}\n'
            'resource "auth0_prompt_screen_partial" "real" {\n  prompt_type = "signup"\n  screen_name = "signup"\n'
            '  insertion_points {\n    form_content_start = "<b>hi</b>"\n  }\n}\n',
            cfg={"skip_unless_has": {"auth0_prompt_screen_partial": ["insertion_points"]},
                 "depends_on": {"auth0_prompt_screen_partial": ["auth0_branding.branding"]}})
        code = (tmp / "mod/auth0_prompt_screen_partial.tf").read_text()
        self.assertNotIn('"empty"', code)
        self.assertIn('"real"', code)
        self.assertIn("depends_on = [auth0_branding.branding]", code)
        self.assertIn("SKIPPED    auth0_prompt_screen_partial.empty", (tmp / "exp/transform-report.txt").read_text())
        shutil.rmtree(tmp, ignore_errors=True)

    def test_connection_clients_become_one_resource_per_app_and_unknown_ids_are_reported(self):
        tmp = self._run(
            'resource "auth0_connection_clients" "db" {\n  connection_id = "con_abcdef1234567890"\n'
            '  enabled_clients = ["APPONE1234567890", "APPTWO1234567890", "PLATFORMAPP1234567"]\n}\n',
            imports='import {\n  id = "con_abcdef1234567890"\n  to = auth0_connection.db\n}\n'
                    'import {\n  id = "APPONE1234567890"\n  to = auth0_client.one\n}\n'
                    'import {\n  id = "APPTWO1234567890"\n  to = auth0_client.two\n}\n')
        code = (tmp / "mod/auth0_connection_client.tf").read_text()
        self.assertEqual(code.count("resource \"auth0_connection_client\""), 2)
        self.assertIn("auth0_client.one.client_id", code)
        self.assertIn("auth0_client.two.client_id", code)
        self.assertIn("UNRESOLVED auth0_connection_clients.db", (tmp / "exp/transform-report.txt").read_text())
        shutil.rmtree(tmp, ignore_errors=True)

    def test_grants_and_scopes_reference_the_api_resource_so_terraform_orders_them(self):
        tmp = self._run(
            'resource "auth0_resource_server" "api" {\n  identifier = "https://api.example.com"\n  name = "A"\n}\n'
            'resource "auth0_resource_server_scopes" "api" {\n  resource_server_identifier = "https://api.example.com"\n'
            '  scopes {\n    name = "read:x"\n  }\n}\n'
            'resource "auth0_client_grant" "g" {\n  audience = "https://api.example.com"\n  client_id = "x"\n}\n'
            'resource "auth0_client_grant" "other" {\n  audience = "https://unmanaged.example.com"\n  client_id = "x"\n}\n')
        scopes = (tmp / "mod/auth0_resource_server_scopes.tf").read_text()
        grants = (tmp / "mod/auth0_client_grant.tf").read_text()
        self.assertIn("auth0_resource_server.api.identifier", scopes)
        self.assertIn("auth0_resource_server.api.identifier", grants)
        self.assertIn('"https://unmanaged.example.com"', grants)          # an API we do not manage stays a plain string
        shutil.rmtree(tmp, ignore_errors=True)

    def test_credential_shaped_values_never_reach_git(self):
        sid = "AC" + "0123456789abcdef" * 2
        tmp = self._run(
            f'resource "auth0_phone_provider" "twilio" {{\n  name = "twilio"\n  configuration {{\n    sid = "{sid}"\n'
            f'    default_from = "+15005550006"\n  }}\n}}\n'
            f'resource "auth0_email_provider" "e" {{\n  name = "x"\n  default_from_address = "{sid}"\n}}\n',
            cfg={"secret_value_patterns": ['"AC[0-9a-f]{32}"'], "env_attrs": {"auth0_phone_provider": ["configuration.default_from"]}})
        text = "".join(p.read_text() for p in (tmp / "mod").glob("*.tf")) + (tmp / "cat/overrides.catalog.json").read_text() \
            + (tmp / "cat/secrets.catalog.json").read_text()
        self.assertNotIn(sid, text)                                                     # nowhere in generated files or catalogs
        keys = json.loads((tmp / "cat/secrets.catalog.json").read_text())["keys"]
        self.assertIn("auth0_phone_provider.twilio.configuration.sid", keys)
        self.assertIn("auth0_email_provider.e.default_from_address", keys)
        self.assertIn("+15005550006", (tmp / "cat/overrides.catalog.json").read_text())  # ordinary values are unaffected
        shutil.rmtree(tmp, ignore_errors=True)

    def test_output_does_not_depend_on_the_order_the_cli_emits_resources(self):
        blocks = [f'resource "auth0_role" "r{i}" {{\n  name = "role {i}"\n}}\n' for i in range(5)]
        outs = []
        for order in (blocks, list(reversed(blocks)), blocks[2:] + blocks[:2]):
            tmp = self._run("".join(order))
            outs.append((tmp / "mod/auth0_role.tf").read_text())
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0], outs[2])

    def test_heredoc_with_braces_preserved(self):
        a = self.read("auth0_action.tf")
        self.assertIn('if (event.tenant.id == "x") { api.access.deny("no"); }', a)
        self.assertIn("$${event.user.email}", a)

    def test_outputs_generated(self):
        o = self.read("auth0_outputs.tf")
        self.assertIn('"Web App" = auth0_client.web_app.client_id', o)
        self.assertIn('"Things API" = auth0_resource_server.api.id', o)


class AdoptTest(unittest.TestCase):
    def test_matches_only_unambiguous_names(self):
        cfg = {"auth0_connection": {"db": "Username-Password-Authentication"},
               "auth0_client": {"app": "Dup", "other": "Missing"}}
        data = {"auth0_connection": [{"name": "Username-Password-Authentication", "id": "con_abc"}],
                "auth0_client": [{"name": "Dup", "client_id": "a"}, {"name": "Dup", "client_id": "b"}]}
        text, warns = adopt.build_imports(cfg, lambda t: data[t])
        self.assertIn('to = module.tenant_config.auth0_connection.db\n  id = "con_abc"', text)
        self.assertNotIn("auth0_client.app", text)
        self.assertNotIn("auth0_client.other", text)
        self.assertEqual(len(warns), 1)

    def test_config_names_reads_module(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "auth0_connection.tf").write_text(
                'resource "auth0_connection" "db" {\n  name     = "Username-Password-Authentication"\n'
                '  strategy = "auth0"\n}\n')
            self.assertEqual(adopt.config_names(d),
                             {"auth0_connection": {"db": "Username-Password-Authentication"}})


def plan(*changes):
    return {"resource_changes": [
        {"address": a, "change": {"actions": acts, "before": None, "after": after}}
        for a, acts, after in changes]}


class PlanToolsTest(unittest.TestCase):
    CFG = {"block_destroy_envs": ["prod"], "forbidden_patterns": {"prod": ["localhost"]}, "ignore_addresses": []}

    def test_hash_stable_and_sensitive_to_change(self):
        p1 = plan(("a.b", ["create"], {"x": 1}))
        p2 = plan(("a.b", ["create"], {"x": 1}))
        p3 = plan(("a.b", ["create"], {"x": 2}))
        self.assertEqual(plan_tools.plan_hash(p1), plan_tools.plan_hash(p2))
        self.assertNotEqual(plan_tools.plan_hash(p1), plan_tools.plan_hash(p3))

    def test_noop_ignored(self):
        self.assertEqual(plan_tools.plan_hash(plan(("a.b", ["no-op"], {}))), plan_tools.plan_hash(plan()))

    def test_policy_blocks_destroy_and_localhost_in_prod(self):
        v = plan_tools.policy(plan(("a.b", ["delete"], None), ("a.c", ["create"], {"cb": "http://localhost:3000"})),
                              "prod", self.CFG, False)
        self.assertEqual(len(v), 2)
        self.assertEqual(plan_tools.policy(plan(("a.b", ["delete"], None)), "prod", self.CFG, True), [])
        self.assertEqual(plan_tools.policy(plan(("a.c", ["create"], {"cb": "http://localhost"})), "sit", self.CFG, False), [])


class FakeAws:
    """In-memory stand-in for the `aws` CLI used by env_values."""

    def __init__(self, secrets=None, params=None):
        self.secrets, self.params, self.calls = dict(secrets or {}), dict(params or {}), []

    def __call__(self, args, stdin=None):
        self.calls.append((args, stdin))
        svc, op = args[0], args[1]
        opt = lambda f: args[args.index(f) + 1]
        if (svc, op) == ("secretsmanager", "get-secret-value"):
            sid = opt("--secret-id")
            if sid not in self.secrets:
                raise env_values.AwsError("ResourceNotFoundException: no value")
            return self.secrets[sid] + "\n"
        if (svc, op) == ("secretsmanager", "put-secret-value"):
            self.secrets[opt("--secret-id")] = stdin
            return ""
        if (svc, op) == ("ssm", "get-parameter"):
            n = opt("--name")
            if n not in self.params:
                raise env_values.AwsError("ParameterNotFound")
            return self.params[n] + "\n"
        if (svc, op) == ("ssm", "put-parameter"):
            self.params[opt("--name")] = opt("--value")
            return ""
        raise AssertionError(args)


class EnvValuesTest(unittest.TestCase):
    def setUp(self):
        self.aws = FakeAws(
            secrets={"auth0/pre/m2m": json.dumps({"client_id": "cid", "client_secret": "csecret-123"}),
                     "auth0/pre/tenant-secrets": json.dumps({"a.b": "pw"})},
            params={"/auth0/pre/domain": "acme-pre.eu.auth0.com",
                    "/auth0/pre/overrides": json.dumps({"x.y": ["https://pre.example.com"]})})
        self._old = env_values.RUNNER
        env_values.RUNNER = self.aws

    def tearDown(self):
        env_values.RUNNER = self._old

    def test_analyze_finds_gaps_and_stale_keys(self):
        r = env_values.analyze(["s1", "s2", "s3"], ["o1", "o2"], ["s1", "zz"], ["o1", "typo"], ["s3"], [])
        self.assertEqual(r["missing_secrets"], ["s2"])
        self.assertEqual(r["unknown_secrets"], ["zz"])
        self.assertEqual(r["unset_overrides"], ["o2"])
        self.assertEqual(r["unknown_overrides"], ["typo"])

    def test_accepted_override_is_not_a_gap(self):
        r = env_values.analyze([], ["o1", "o2"], [], ["o1"], [], ["o2"])
        self.assertEqual(r["unset_overrides"], [])

    def test_build_env_exposes_everything_to_child_only(self):
        e = env_values.build_env("pre", "m2m", False, base={})
        self.assertEqual(e["AUTH0_DOMAIN"], "acme-pre.eu.auth0.com")
        self.assertEqual(e["AUTH0_CLIENT_SECRET"], "csecret-123")
        self.assertEqual(json.loads(e["TF_VAR_secrets"]), {"a.b": "pw"})
        self.assertEqual(json.loads(e["TF_VAR_overrides"]), {"x.y": ["https://pre.example.com"]})
        self.assertEqual(e["TF_VAR_environment"], "pre")

    def test_creds_only_skips_tenant_values_and_missing_containers_are_empty(self):
        e = env_values.build_env("pre", "m2m", True, base={})
        self.assertNotIn("TF_VAR_secrets", e)
        del self.aws.secrets["auth0/pre/tenant-secrets"]
        e = env_values.build_env("pre", "m2m", False, base={})
        self.assertEqual(json.loads(e["TF_VAR_secrets"]), {})

    def test_missing_m2m_fails_clearly(self):
        self.aws.secrets["auth0/pre/m2m"] = "{}"
        with self.assertRaises(SystemExit):
            env_values.build_env("pre", "m2m", False, base={})

    def test_put_secret_merges_and_never_puts_value_on_command_line(self):
        env_values.read_hidden = lambda prompt: "s3cret-value"
        try:
            with tempfile.TemporaryDirectory() as d:
                a = type("A", (), {"env": "pre", "key": "new.key", "force": True})
                env_values.cmd_put_secret(a)
        finally:
            del env_values.read_hidden
        stored = json.loads(self.aws.secrets["auth0/pre/tenant-secrets"])
        self.assertEqual(stored, {"a.b": "pw", "new.key": "s3cret-value"})
        put_calls = [c for c in self.aws.calls if c[0][1] == "put-secret-value"]
        self.assertTrue(all("s3cret-value" not in " ".join(c[0]) for c in put_calls))

    def test_put_override_merges_json(self):
        a = type("A", (), {"env": "pre", "key": "k2", "value": '["https://a"]', "force": True})
        env_values.cmd_put_override(a)
        self.assertEqual(json.loads(self.aws.params["/auth0/pre/overrides"]),
                         {"x.y": ["https://pre.example.com"], "k2": ["https://a"]})

    def test_exec_parses_options_before_double_dash(self):
        self.aws.secrets["auth0/sit/m2m-plan"] = json.dumps({"client_id": "pid", "client_secret": "psecret-123"})
        self.aws.params["/auth0/sit/domain"] = "sit.cic-demo-platform.auth0app.com"
        captured = {}
        orig = env_values.os.execvpe
        env_values.os.execvpe = lambda f, args, env: captured.update(f=f, args=args, env=env)
        try:
            env_values.main(["exec", "sit", "--creds", "m2m-plan", "--creds-only", "--", "echo", "hi", "--creds"])
        finally:
            env_values.os.execvpe = orig
        self.assertEqual(captured["args"], ["echo", "hi", "--creds"])        # command untouched, incl. its own flags
        self.assertEqual(captured["env"]["AUTH0_CLIENT_ID"], "pid")          # plan credentials were used
        self.assertEqual(captured["env"]["AUTH0_DOMAIN"], "sit.cic-demo-platform.auth0app.com")
        self.assertNotIn("TF_VAR_secrets", captured["env"])                  # --creds-only honoured

    def test_rm_secret_and_rm_override_remove_only_the_named_key(self):
        env_values.cmd_rm_secret(type("A", (), {"env": "pre", "key": "a.b"}))
        self.assertEqual(json.loads(self.aws.secrets["auth0/pre/tenant-secrets"]), {})
        env_values.cmd_rm_override(type("A", (), {"env": "pre", "key": "x.y"}))
        self.assertEqual(json.loads(self.aws.params["/auth0/pre/overrides"]), {})
        with self.assertRaises(SystemExit):
            env_values.cmd_rm_override(type("A", (), {"env": "pre", "key": "does.not.exist"}))

    def test_set_domain_rejects_urls_and_accepts_demo_platform_domains(self):
        for bad in ("https://dev.example.auth0.com", "dev.example.auth0.com/", "dev"):
            with self.assertRaises(SystemExit):
                env_values.cmd_set_domain(type("A", (), {"env": "dev", "domain": bad}))
        env_values.cmd_set_domain(type("A", (), {"env": "dev", "domain": "dev.cic-demo-platform.auth0app.com"}))
        self.assertEqual(self.aws.params["/auth0/dev/domain"], "dev.cic-demo-platform.auth0app.com")

    def test_put_m2m_plan_for_dev_gives_a_clear_message(self):
        orig_input, orig_hidden = __builtins__["input"] if isinstance(__builtins__, dict) else __builtins__.input, env_values.read_hidden
        import builtins
        builtins.input = lambda *a: "cid"
        env_values.read_hidden = lambda p: "sec"
        def runner(args, stdin=None):
            raise env_values.AwsError("ResourceNotFoundException: Secrets Manager can't find the specified secret.")
        env_values.RUNNER = runner
        try:
            with self.assertRaises(SystemExit) as cm:
                env_values.cmd_put_m2m(type("A", (), {"env": "dev", "creds": "m2m-plan"}))
            self.assertIn("only for the target environments", str(cm.exception))
        finally:
            builtins.input = orig_input
            env_values.read_hidden = orig_hidden

    def test_report_marks_blocking_for_strict(self):
        r = {"missing_secrets": ["s"], "unknown_secrets": [], "unset_overrides": [], "unknown_overrides": []}
        self.assertIn("blocking", env_values.report_markdown("prod", r, True))
        self.assertIn("non-blocking", env_values.report_markdown("sit", r, False))


class NetUtilTest(unittest.TestCase):
    def test_context_verifies_and_falls_back_when_python_has_no_cas(self):
        import ssl
        ctx = netutil.ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)       # verification is never disabled
        self.assertTrue(ctx.check_hostname)
        self.assertGreater(ctx.cert_store_stats()["x509_ca"] + len(ctx.get_ca_certs()), 0)


class ExportExtraTest(unittest.TestCase):
    STREAM = {"id": "est_abc", "name": "Test Dev", "status": "enabled",
              "subscriptions": [{"event_type": "user.created"}, {"event_type": "connection.updated"}],
              "destination": {"type": "webhook", "configuration": {
                  "webhook_endpoint": "https://hooks.example.com/dev", "webhook_authorization": {"method": "bearer"}}}}

    def test_webhook_stream_is_generated_with_a_sensitive_placeholder_and_an_import_block(self):
        res, imp, names = export_extra.generate([self.STREAM])
        self.assertEqual(names, ["test_dev"])
        self.assertIn('resource "auth0_event_stream" "test_dev"', res)
        self.assertIn('subscriptions    = ["connection.updated", "user.created"]', res)
        self.assertIn("token = null # sensitive", res)
        self.assertIn('id = "est_abc"', imp)
        self.assertIn("to = auth0_event_stream.test_dev", imp)

    def test_generated_stream_flows_through_the_transform(self):
        res, imp, _ = export_extra.generate([self.STREAM])
        tmp = Path(tempfile.mkdtemp())
        (tmp / "exp").mkdir()
        (tmp / "exp/auth0_generated.tf").write_text("")
        (tmp / "exp/auth0_extra_generated.tf").write_text(res)
        (tmp / "exp/auth0_extra_import.tf").write_text(imp)
        (tmp / "t.json").write_text(json.dumps({"env_attrs": {"auth0_event_stream": ["webhook_configuration.webhook_endpoint"]}}))
        transform.main(["--export-dir", str(tmp / "exp"), "--module-dir", str(tmp / "mod"), "--catalog-dir", str(tmp / "cat"),
                        "--config", str(tmp / "t.json")])
        code = (tmp / "mod/auth0_event_stream.tf").read_text()
        self.assertIn('var.secrets["auth0_event_stream.test_dev.webhook_configuration.webhook_authorization.token"]', code)
        self.assertIn('var.overrides["auth0_event_stream.test_dev.webhook_configuration.webhook_endpoint"]', code)
        shutil.rmtree(tmp, ignore_errors=True)

    def test_names_are_unique_and_safe(self):
        streams = [dict(self.STREAM, name="My Stream!"), dict(self.STREAM, id="est_2", name="my stream")]
        _, _, names = export_extra.generate(streams)
        self.assertEqual(names, ["my_stream", "my_stream_2"])


class AdoptPairsTest(unittest.TestCase):
    def test_existing_app_on_connection_is_imported_as_a_pair_and_new_ones_are_not(self):
        cfg = {"auth0_connection": {"db": "Username-Password-Authentication"}, "auth0_client": {"one": "One", "two": "Two"}}
        data = {"auth0_connection": [{"name": "Username-Password-Authentication", "id": "con_1"}],
                "auth0_client": [{"name": "One", "client_id": "kid1"}, {"name": "Two", "client_id": "kid2"}]}
        pairs = [("db_one", "db", "one"), ("db_two", "db", "two")]
        text, _ = adopt.build_imports(cfg, lambda t: data[t], pairs, lambda cid: ["kid1"] if cid == "con_1" else [])
        self.assertIn('to = module.tenant_config.auth0_connection_client.db_one', text)
        self.assertIn('id = "con_1::kid1"', text)
        self.assertNotIn("db_two", text)                      # not enabled yet: will simply be created

    def test_pairs_are_read_from_the_generated_module(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "auth0_connection_client.tf").write_text(
                'resource "auth0_connection_client" "db_one" {\n  connection_id = auth0_connection.db.id\n'
                '  client_id     = auth0_client.one.client_id\n}\n')
            self.assertEqual(adopt.config_pairs(d), [("db_one", "db", "one")])


class SmokeTest(unittest.TestCase):
    def fake(self, token_code=200, statuses=None):
        statuses = statuses or {}
        def fetch(method, url, headers=None, body=None):
            if url.endswith("/oauth/token"):
                return token_code, json.dumps({"access_token": "t"} if token_code == 200 else
                                              {"error_description": "Unauthorized"}).encode()
            for _, path in smoke.PROBES:
                if url.endswith(path):
                    c = statuses.get(path, 200)
                    return c, json.dumps({"message": "Insufficient scope, expected read:forms"}).encode() if c == 403 else b"{}"
            raise AssertionError(url)
        return fetch

    def test_all_ok(self):
        res, ok = smoke.run("dev.cic-demo-platform.auth0app.com", "id", "sec", self.fake())
        self.assertTrue(ok)
        self.assertEqual(len(res), len(smoke.PROBES) + 1)

    def test_bad_credentials_stop_early(self):
        res, ok = smoke.run("x.auth0.com", "id", "bad", self.fake(token_code=401))
        self.assertFalse(ok)
        self.assertEqual(res[0][:2], ("token", 401))

    def test_missing_scope_is_named_and_404_explained(self):
        res, ok = smoke.run("x.auth0.com", "id", "s", self.fake(statuses={"/api/v2/forms?per_page=1": 403,
                                                                            "/api/v2/event-streams": 404}))
        d = {n: (c, note) for n, c, note in res}
        self.assertFalse(ok)
        self.assertIn("read:forms", d["forms"][1])
        self.assertIn("not available", d["event streams"][1])

    def test_uncustomised_email_template_404_is_not_a_failure(self):
        res, ok = smoke.run("x.auth0.com", "id", "s", self.fake(statuses={"/api/v2/email-templates/verify_email": 404}))
        self.assertTrue(ok)

    def test_fresh_tenant_without_email_provider_is_not_a_failure(self):
        res, ok = smoke.run("x.auth0.com", "id", "s", self.fake(statuses={"/api/v2/emails/provider?fields=name": 404}))
        self.assertTrue(ok)

    def test_hostname_scan_sees_auth0app_hosts(self):
        import re
        self.assertTrue(re.findall(r"[\w.-]+\.auth0(?:app)?\.com", "https://sit.cic-demo-platform.auth0app.com/cb"))


if __name__ == "__main__":
    unittest.main()
