import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import setup_dsh_codex as mod


class TestSetupDshCodex(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dsh_home = Path(self.tmp.name) / ".dsh"
        (self.dsh_home / "profiles" / "desktop" / "node_modules" / mod.PLUGIN_NAME).mkdir(
            parents=True, exist_ok=True
        )
        (self.dsh_home / "plugins" / "subscriptions").mkdir(parents=True, exist_ok=True)

        (self.dsh_home / "profiles" / "desktop" / "package.json").write_text(
            json.dumps(
                {
                    "name": "dsh-profile-desktop",
                    "dependencies": {mod.PLUGIN_NAME: "^0.9.16"},
                    "dsh": {"profile": {"bundles": [mod.PLUGIN_NAME]}},
                }
            ),
            encoding="utf-8",
        )
        (
            self.dsh_home
            / "profiles"
            / "desktop"
            / "node_modules"
            / mod.PLUGIN_NAME
            / "package.json"
        ).write_text(json.dumps({"name": mod.PLUGIN_NAME, "version": "0.9.16"}), encoding="utf-8")

        (self.dsh_home / "profiles" / "desktop" / "cordis.patch.yml").write_text(
            "\n".join(
                [
                    "- id: ui-chat",
                    '  name: "@deepseek-ai/dsh-client-ui-chat"',
                    "  config:",
                    "    transcriptView: standard",
                    "- id: agent-default-model",
                    '  name: "@deepseek-ai/dsh-agent-default-model"',
                    "  config:",
                    "    provider: deepseek",
                    "    model: deepseek-chat",
                    "- id: permission",
                    '  name: "@deepseek-ai/dsh-permission-presets"',
                    "",
                ]
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_status_redacts_tokens_and_proxy_password(self) -> None:
        secret_access = "eyJ_SUPER_SECRET_ACCESS_TOKEN"
        secret_refresh = "rt_SUPER_SECRET_REFRESH_TOKEN"
        (self.dsh_home / "plugins" / "subscriptions" / "auth.json").write_text(
            json.dumps(
                {
                    "codex": {
                        "default": "acc-1",
                        "accounts": {
                            "acc-1": {
                                "accessToken": secret_access,
                                "refreshToken": secret_refresh,
                                "expiresAt": 4102444800000,
                                "emailAddress": "tester@example.com",
                                "planType": "prolite",
                            }
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.dsh_home / "plugins" / "subscriptions" / "proxy.json").write_text(
            json.dumps(
                {
                    "enabled": True,
                    "url": "http://127.0.0.1:7897",
                    "password": "my-secret-proxy-password",
                    "bypass": ["localhost", "127.0.0.1"],
                }
            ),
            encoding="utf-8",
        )

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(["--dsh-home", str(self.dsh_home), "status", "--json"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertNotIn(secret_access, out)
        self.assertNotIn(secret_refresh, out)
        self.assertNotIn("my-secret-proxy-password", out)

        parsed = json.loads(out)
        self.assertTrue(parsed["auth"]["logged_in"])
        self.assertEqual(parsed["auth"]["accounts"][0]["email"], "tester@example.com")
        self.assertEqual(parsed["proxy"]["password"], "***")
        self.assertEqual(parsed["profiles"][0]["plugin_installed_version"], "0.9.16")

    def test_setup_dry_run_does_not_modify_files(self) -> None:
        proxy_path = self.dsh_home / "plugins" / "subscriptions" / "proxy.json"
        patch_path = self.dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
        before_patch = patch_path.read_text(encoding="utf-8")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(
                [
                    "--dsh-home",
                    str(self.dsh_home),
                    "setup",
                    "--skip-install",
                    "--proxy",
                    "http://127.0.0.1:7897",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertFalse(proxy_path.exists())
        self.assertEqual(patch_path.read_text(encoding="utf-8"), before_patch)

    def test_setup_without_proxy_leaves_proxy_untouched(self) -> None:
        proxy_path = self.dsh_home / "plugins" / "subscriptions" / "proxy.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(
                [
                    "--dsh-home",
                    str(self.dsh_home),
                    "setup",
                    "--skip-install",
                    "--apply",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertFalse(proxy_path.exists())

    def test_setup_apply_updates_proxy_patch_and_visible_models(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(
                [
                    "--dsh-home",
                    str(self.dsh_home),
                    "setup",
                    "--skip-install",
                    "--proxy",
                    "http://127.0.0.1:7897",
                    "--default-model",
                    "gpt-6.2-sol",
                    "--reasoning-effort",
                    "high",
                    "--sync-visible-models",
                    "--visible-models",
                    "gpt-6.2-sol",
                    "gpt-6.1-sol",
                    "--apply",
                ]
            )
        self.assertEqual(rc, 0)

        proxy_data = json.loads(
            (self.dsh_home / "plugins" / "subscriptions" / "proxy.json").read_text(encoding="utf-8")
        )
        self.assertTrue(proxy_data["enabled"])
        self.assertEqual(proxy_data["url"], "http://127.0.0.1:7897")

        patch_text = (self.dsh_home / "profiles" / "desktop" / "cordis.patch.yml").read_text(
            encoding="utf-8"
        )
        dm = mod.parse_agent_default_model(patch_text)
        self.assertEqual(
            dm,
            {"provider": "codex", "model": "gpt-6.2-sol", "reasoningEffort": "high"},
        )
        self.assertIn("- id: ui-chat", patch_text)
        self.assertIn("- id: permission", patch_text)

        backups = list((self.dsh_home / "profiles" / "desktop").glob("cordis.patch.yml.bak-*"))
        self.assertEqual(len(backups), 1)

        settings_data = json.loads(
            (self.dsh_home / "plugins" / "subscriptions" / "provider-settings.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            settings_data["providers"]["codex"]["visibleModels"],
            ["gpt-6.2-sol", "gpt-6.1-sol"],
        )

    def test_upgrade_dry_run(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(["--dsh-home", str(self.dsh_home), "upgrade"])
        self.assertEqual(rc, 0)
        self.assertIn("update --latest dsh-plugin-subscriptions", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
