import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import setup_dsh_codex as mod


def make_fake_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    body = (
        base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8"))
        .rstrip(b"=")
        .decode("ascii")
    )
    return f"{header}.{body}.signature"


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

    def test_missing_dsh_prints_download_reminder(self) -> None:
        empty_home = Path(self.tmp.name) / "nonexistent-dsh"
        buf = io.StringIO()
        with (
            mock.patch.object(mod, "find_dsh_cli", return_value=None),
            mock.patch.object(
                mod,
                "find_egolite",
                return_value={"installed": False, "browser_exe": None, "cli_path": None},
            ),
        ):
            with redirect_stdout(buf):
                rc = mod.main(["--dsh-home", str(empty_home), "status"])
        self.assertEqual(rc, 0)
        self.assertIn(mod.DSH_RELEASES_URL, buf.getvalue())
        self.assertIn(mod.EGOLITE_DOWNLOAD_URL, buf.getvalue())
        self.assertIn(mod.EGOLITE_WINGET_CMD, buf.getvalue())

        buf2 = io.StringIO()
        with (
            mock.patch.object(mod, "find_dsh_cli", return_value=None),
            mock.patch.object(
                mod,
                "find_egolite",
                return_value={"installed": False, "browser_exe": None, "cli_path": None},
            ),
        ):
            with redirect_stdout(buf2):
                rc2 = mod.main(["--dsh-home", str(empty_home), "setup", "--apply"])
        self.assertEqual(rc2, 2)
        self.assertIn(mod.DSH_RELEASES_URL, buf2.getvalue())

    def test_open_in_browser_egolite_launch_and_no_unwanted_fallback(self) -> None:
        # 1. ego(lite) installed and launches cleanly
        with (
            mock.patch.object(
                mod,
                "find_egolite",
                return_value={"installed": True, "browser_exe": "/opt/ego/ego", "cli_path": None},
            ),
            mock.patch.object(mod.subprocess, "Popen") as mock_popen,
        ):
            launched, reason = mod.open_in_browser("https://example.com/auth", None)
        self.assertEqual(launched, "/opt/ego/ego")
        self.assertIsNone(reason)
        mock_popen.assert_called_once()

        # 2. ego(lite) missing: prints install reminder, returns (None, reason), does NOT open other browser
        buf = io.StringIO()
        with (
            mock.patch.object(
                mod,
                "find_egolite",
                return_value={"installed": False, "browser_exe": None, "cli_path": None},
            ),
            mock.patch.object(mod.webbrowser, "open") as mock_wb,
            redirect_stdout(buf),
        ):
            launched2, reason2 = mod.open_in_browser("https://example.com/auth", "egolite")
        self.assertIsNone(launched2)
        self.assertIn("not installed", reason2 or "")
        self.assertIn(mod.EGOLITE_DOWNLOAD_URL, buf.getvalue())
        mock_wb.assert_not_called()

        # 3. ego(lite) executable fails to launch (OSError): caught cleanly, no fallback browser
        with (
            mock.patch.object(
                mod,
                "find_egolite",
                return_value={"installed": True, "browser_exe": "/opt/ego/ego", "cli_path": None},
            ),
            mock.patch.object(mod.subprocess, "Popen", side_effect=OSError("launch blocked")),
            mock.patch.object(mod.webbrowser, "open") as mock_wb2,
        ):
            launched3, reason3 = mod.open_in_browser("https://example.com/auth", "egolite")
        self.assertIsNone(launched3)
        self.assertIn("failed to launch ego(lite)", reason3 or "")
        mock_wb2.assert_not_called()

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
                    "--login",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertFalse(proxy_path.exists())
        self.assertEqual(patch_path.read_text(encoding="utf-8"), before_patch)
        self.assertIn("Launch OAuth login for Codex via browser=egolite", buf.getvalue())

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

    def test_build_and_save_codex_session_matches_plugin_schema(self) -> None:
        id_token = make_fake_jwt(
            {
                "email": "alice@example.com",
                "https://api.openai.com/auth": {
                    "chatgpt_account_id": "acct-uuid-123",
                    "chatgpt_user_id": "user-xyz-789",
                    "chatgpt_plan_type": "prolite",
                },
            }
        )
        access_token = make_fake_jwt({"exp": 4102444800})
        key, session = mod.build_codex_session(
            {
                "access_token": access_token,
                "refresh_token": "rt.fake.refresh",
                "id_token": id_token,
                "expires_in": 3600,
            }
        )
        self.assertEqual(key, '["acct-uuid-123","user","user-xyz-789"]')
        self.assertEqual(session["accountId"], "acct-uuid-123")
        self.assertEqual(session["emailAddress"], "alice@example.com")
        self.assertEqual(session["planType"], "prolite")

        auth_path = mod.save_codex_session(self.dsh_home, key, session)
        saved = json.loads(auth_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["codex"]["default"], key)
        self.assertIn(key, saved["codex"]["accounts"])

    def test_build_codex_authorize_url(self) -> None:
        verifier, challenge = mod.create_pkce_pair()
        self.assertGreater(len(verifier), 30)
        url = mod.build_codex_authorize_url("http://localhost:1455/auth/callback", "st123", challenge)
        self.assertIn("https://auth.openai.com/oauth/authorize?", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("originator=codex_cli_rs", url)

    def test_upgrade_dry_run(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(["--dsh-home", str(self.dsh_home), "upgrade"])
        self.assertEqual(rc, 0)
        self.assertIn("update --latest dsh-plugin-subscriptions", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
