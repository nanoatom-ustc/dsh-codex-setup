#!/usr/bin/env python3
"""DSH (DeepSeek Harness) Codex integration helper via `dsh-plugin-subscriptions`.

Pure Python standard-library CLI (Python 3.10+, zero third-party dependencies).
Works on Windows, macOS, and Linux.
All mutating subcommands (`setup`, `upgrade`) default to dry-run preview mode;
pass `--apply` to perform actual changes (existing config files are backed up first).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

__version__ = "0.3.1"

PLUGIN_NAME = "dsh-plugin-subscriptions"
DSH_REPO_URL = "https://github.com/deepseek-ai/deepseek-harness"
DSH_RELEASES_URL = "https://github.com/deepseek-ai/deepseek-harness/releases"

EGOLITE_DOWNLOAD_URL = "https://lite.ego.app/"
EGOLITE_REPO_URL = "https://github.com/citrolabs/ego-lite"
EGOLITE_WINGET_CMD = "winget install -e --id CitroLabs.EgoLite"

DEFAULT_BROWSER = "egolite"
DEFAULT_PROXY_BYPASS = ["localhost", "127.0.0.1"]
DEFAULT_MODEL = "gpt-6.1-sol"
DEFAULT_REASONING_EFFORT = "medium"
DEFAULT_VISIBLE_MODELS = [
    "gpt-6.2-sol",
    "gpt-6.2-astra",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6-astra",
]

# OpenAI OAuth constants matching `dsh-plugin-subscriptions` / official Codex CLI
CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
CODEX_TOKEN_URL = "https://auth.openai.com/oauth/token"
CODEX_SCOPE = "openid profile email offline_access api.connectors.read api.connectors.invoke"
CODEX_CALLBACK_PATH = "/auth/callback"
CODEX_CALLBACK_PORTS = (1455, 1457)

COMMON_WINDOWS_DSH_CLI_PATHS = [
    Path.home() / r"AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd",
    Path(r"C:\Program Files\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
    Path(r"D:\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
]

COMMON_WINDOWS_BROWSERS: dict[str, list[Path]] = {
    "egolite": [
        Path(r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe"),
        Path(r"C:\Program Files (x86)\Citro Labs\ego lite\Application\ego.exe"),
        Path.home() / r"AppData\Local\Programs\ego-lite\ego.exe",
        Path.home() / r"AppData\Local\Citro Labs\ego lite\Application\ego.exe",
    ],
    "edge": [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ],
    "chrome": [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe",
    ],
}

COMMON_MACOS_EGOLITE_PATHS = [
    Path("/Applications/ego lite.app/Contents/MacOS/ego"),
    Path("/Applications/ego.app/Contents/MacOS/ego"),
]

OAUTH_SUCCESS_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Login successful</title></head>"
    "<body style='font-family:sans-serif;padding:2rem'>"
    "<h1>Codex login successful</h1>"
    "<p>Credentials have been saved to DeepSeek Harness. You can close this tab now.</p>"
    "</body></html>"
)


def resolve_dsh_home(dsh_home: str | None = None) -> Path:
    if dsh_home:
        return Path(dsh_home).expanduser().resolve()
    env_home = os.environ.get("DSH_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".dsh").resolve()


def find_dsh_cli(explicit: str | None = None) -> str | None:
    if explicit:
        p = Path(explicit).expanduser()
        return str(p) if p.exists() else None
    found = shutil.which("dsh") or shutil.which("dsh.cmd")
    if found:
        return found
    if os.name == "nt":
        for candidate in COMMON_WINDOWS_DSH_CLI_PATHS:
            if candidate.is_file():
                return str(candidate)
    return None


def find_egolite() -> dict[str, Any]:
    """Detect ego(lite) browser executable and `ego-browser` CLI."""
    cli_path = shutil.which("ego-browser")
    browser_exe = shutil.which("ego") or shutil.which("egolite")
    if browser_exe is None:
        if os.name == "nt":
            for candidate in COMMON_WINDOWS_BROWSERS["egolite"]:
                if candidate.is_file():
                    browser_exe = str(candidate)
                    break
        elif sys.platform == "darwin":
            for candidate in COMMON_MACOS_EGOLITE_PATHS:
                if candidate.is_file():
                    browser_exe = str(candidate)
                    break
    return {
        "installed": bool(browser_exe or cli_path),
        "browser_exe": browser_exe,
        "cli_path": cli_path,
    }


def print_missing_dsh_notice() -> None:
    print("\n[!] DeepSeek Harness (DSH) does not appear to be installed on this machine.")
    print(f"    Download latest release : {DSH_RELEASES_URL}")
    print(f"    Project homepage        : {DSH_REPO_URL}")
    print("    After installing, launch DeepSeek Harness once to initialize ~/.dsh,")
    print("    then re-run this script (or pass --dsh-cli <path-to-dsh>).")


def print_missing_egolite_notice() -> None:
    print("\n[!] ego(lite) browser does not appear to be installed on this machine.")
    print(f"    Download ego(lite)      : {EGOLITE_DOWNLOAD_URL}")
    print(f"    GitHub repository       : {EGOLITE_REPO_URL}")
    print(f"    Windows Winget install  : {EGOLITE_WINGET_CMD}")
    print("    Recommended: install ego(lite) and import your browser logins on first launch")
    print("    so AI agents and `login` can work seamlessly with your authenticated session.")
    print("    (To use another browser right now, pass --browser default / edge / chrome.)")


def read_json_safe(path: Path) -> tuple[Any | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except Exception as exc:
        return None, str(exc)


def backup_file(path: Path) -> Path | None:
    if not path.is_file():
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, backup)
    return backup


def discover_profiles(dsh_home: Path) -> list[str]:
    profiles_dir = dsh_home / "profiles"
    if not profiles_dir.is_dir():
        return []
    result: list[str] = []
    for child in sorted(profiles_dir.iterdir()):
        if child.is_dir() and (child / "package.json").is_file():
            result.append(child.name)
    return result


def parse_agent_default_model(yaml_text: str) -> dict[str, str] | None:
    """Extract `agent-default-model` config block from `cordis.patch.yml` without PyYAML."""
    lines = yaml_text.splitlines()
    in_block = False
    in_config = False
    result: dict[str, str] = {}
    for line in lines:
        if re.match(r"^- id:\s*agent-default-model\s*$", line):
            in_block = True
            in_config = False
            continue
        if in_block:
            if re.match(r"^- ", line):
                break
            if re.match(r"^\s{2}config:\s*$", line):
                in_config = True
                continue
            if in_config:
                m = re.match(r"^\s{4}([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
                if m:
                    val = m.group(2).strip().strip('"').strip("'")
                    result[m.group(1)] = val
                elif line.strip() and not line.startswith("    "):
                    in_config = False
    return result or None


def upsert_agent_default_model(yaml_text: str, model: str, reasoning_effort: str) -> str:
    """Idempotently update or append `agent-default-model` in `cordis.patch.yml`."""
    new_block = [
        "- id: agent-default-model",
        '  name: "@deepseek-ai/dsh-agent-default-model"',
        "  config:",
        "    provider: codex",
        f"    model: {model}",
        f"    reasoningEffort: {reasoning_effort}",
    ]
    lines = yaml_text.splitlines()
    start_idx: int | None = None
    end_idx: int | None = None

    for idx, line in enumerate(lines):
        if re.match(r"^- id:\s*agent-default-model\s*$", line):
            start_idx = idx
            end_idx = len(lines)
            for j in range(idx + 1, len(lines)):
                if re.match(r"^- ", lines[j]):
                    end_idx = j
                    break
            break

    if start_idx is not None and end_idx is not None:
        updated = lines[:start_idx] + new_block + lines[end_idx:]
    else:
        trimmed = list(lines)
        while trimmed and trimmed[-1].strip() == "":
            trimmed.pop()
        updated = trimmed + new_block

    return "\n".join(updated) + "\n"


def inspect_profile(dsh_home: Path, profile: str) -> dict[str, Any]:
    profile_dir = dsh_home / "profiles" / profile
    pkg_path = profile_dir / "package.json"
    patch_path = profile_dir / "cordis.patch.yml"

    info: dict[str, Any] = {
        "profile": profile,
        "exists": profile_dir.is_dir(),
        "plugin_declared": False,
        "plugin_version_spec": None,
        "plugin_bundled": False,
        "plugin_installed_version": None,
        "default_model": None,
    }
    pkg, pkg_err = read_json_safe(pkg_path)
    if pkg_err:
        info["package_error"] = pkg_err
    elif isinstance(pkg, dict):
        deps = pkg.get("dependencies") or {}
        if isinstance(deps, dict) and PLUGIN_NAME in deps:
            info["plugin_declared"] = True
            info["plugin_version_spec"] = deps[PLUGIN_NAME]
        bundles = ((pkg.get("dsh") or {}).get("profile") or {}).get("bundles") or []
        if isinstance(bundles, list) and PLUGIN_NAME in bundles:
            info["plugin_bundled"] = True

    installed_pkg, _ = read_json_safe(profile_dir / "node_modules" / PLUGIN_NAME / "package.json")
    if isinstance(installed_pkg, dict):
        info["plugin_installed_version"] = installed_pkg.get("version")

    if patch_path.is_file():
        text = patch_path.read_text(encoding="utf-8")
        info["default_model"] = parse_agent_default_model(text)

    return info


def inspect_codex_auth(dsh_home: Path) -> dict[str, Any]:
    """Read-only inspection of `auth.json`. Strictly redacts all tokens."""
    auth_path = dsh_home / "plugins" / "subscriptions" / "auth.json"
    data, err = read_json_safe(auth_path)
    if err:
        return {"exists": True, "error": err, "accounts": []}
    if not isinstance(data, dict):
        return {"exists": False, "accounts": []}

    codex = data.get("codex")
    if not isinstance(codex, dict):
        return {"exists": True, "logged_in": False, "accounts": []}

    default_key = codex.get("default")
    accounts_raw = codex.get("accounts") or {}
    accounts: list[dict[str, Any]] = []
    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)

    if isinstance(accounts_raw, dict):
        for key, item in accounts_raw.items():
            if not isinstance(item, dict):
                continue
            expires_at = item.get("expiresAt")
            expired = isinstance(expires_at, (int, float)) and expires_at <= now_ms
            expires_str = None
            if isinstance(expires_at, (int, float)):
                expires_str = dt.datetime.fromtimestamp(
                    expires_at / 1000, tz=dt.timezone.utc
                ).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
            accounts.append(
                {
                    "is_default": key == default_key,
                    "email": item.get("emailAddress") or "(unknown)",
                    "plan_type": item.get("planType") or "(unknown)",
                    "has_access_token": bool(item.get("accessToken")),
                    "has_refresh_token": bool(item.get("refreshToken")),
                    "expires_at": expires_str,
                    "expired": expired,
                }
            )

    return {
        "exists": True,
        "logged_in": len(accounts) > 0,
        "account_count": len(accounts),
        "accounts": accounts,
    }


def collect_status(dsh_home: Path, explicit_cli: str | None = None) -> dict[str, Any]:
    sub_dir = dsh_home / "plugins" / "subscriptions"
    profiles = discover_profiles(dsh_home)
    profile_infos = [inspect_profile(dsh_home, name) for name in profiles]
    dsh_cli = find_dsh_cli(explicit_cli)
    egolite = find_egolite()

    proxy_data, proxy_err = read_json_safe(sub_dir / "proxy.json")
    if isinstance(proxy_data, dict):
        proxy_safe = {
            k: ("***" if k.lower() in {"password", "pass", "secret"} else v)
            for k, v in proxy_data.items()
        }
    else:
        proxy_safe = None

    models_data, _ = read_json_safe(sub_dir / "models.json")
    codex_models: list[str] = []
    if isinstance(models_data, dict):
        codex_entry = models_data.get("codex")
        if isinstance(codex_entry, dict) and isinstance(codex_entry.get("models"), list):
            codex_models = [
                str(m.get("id")) for m in codex_entry["models"] if isinstance(m, dict) and m.get("id")
            ]

    settings_data, _ = read_json_safe(sub_dir / "provider-settings.json")
    visible_models: list[str] | None = None
    if isinstance(settings_data, dict):
        codex_settings = (settings_data.get("providers") or {}).get("codex")
        if isinstance(codex_settings, dict) and isinstance(codex_settings.get("visibleModels"), list):
            visible_models = [str(m) for m in codex_settings["visibleModels"]]

    return {
        "dsh_home": str(dsh_home),
        "dsh_cli": dsh_cli,
        "dsh_installed": bool(dsh_cli) or len(profile_infos) > 0,
        "dsh_download_url": DSH_RELEASES_URL,
        "egolite": {
            **egolite,
            "download_url": EGOLITE_DOWNLOAD_URL,
        },
        "profiles": profile_infos,
        "auth": inspect_codex_auth(dsh_home),
        "proxy": proxy_safe,
        "proxy_error": proxy_err,
        "cached_models": codex_models,
        "visible_models": visible_models,
    }


def print_status(status: dict[str, Any]) -> None:
    print(f"DSH Home  : {status['dsh_home']}")
    print(f"DSH CLI   : {status['dsh_cli'] or '(not detected)'}")
    egolite = status["egolite"]
    ego_desc = egolite["browser_exe"] or egolite["cli_path"] or "(not detected)"
    print(f"Ego(lite) : {ego_desc}")

    if not status.get("dsh_installed"):
        print_missing_dsh_notice()
    if not egolite.get("installed"):
        print_missing_egolite_notice()

    print("\n[Profiles]")
    if not status["profiles"]:
        print("  (no initialized DSH profiles found)")
    for p in status["profiles"]:
        dm = p.get("default_model")
        dm_str = (
            f"{dm.get('provider')}/{dm.get('model')} ({dm.get('reasoningEffort', '-')})"
            if isinstance(dm, dict)
            else "(not set)"
        )
        print(
            f"  - {p['profile']}: installed={p['plugin_installed_version'] or 'not installed'} "
            f"(spec={p['plugin_version_spec'] or '-'}, bundled={p['plugin_bundled']}), "
            f"default={dm_str}"
        )

    print("\n[Codex Auth (auth.json, redacted)]")
    auth = status["auth"]
    if not auth.get("exists"):
        print("  Not logged in (auth.json not found)")
    elif auth.get("error"):
        print(f"  Read error: {auth['error']}")
    elif not auth.get("accounts"):
        print("  No Codex account logged in")
    else:
        for acc in auth["accounts"]:
            star = "*" if acc["is_default"] else " "
            state = "expired (auto-refreshes)" if acc["expired"] else "valid"
            print(
                f"  {star} {acc['email']} | plan={acc['plan_type']} | "
                f"token={state} | expires={acc['expires_at'] or '-'}"
            )

    print("\n[Plugin Proxy (proxy.json)]")
    proxy = status["proxy"]
    if status.get("proxy_error"):
        print(f"  Read error: {status['proxy_error']}")
    elif isinstance(proxy, dict):
        print(
            f"  enabled={proxy.get('enabled')} | url={proxy.get('url')} | "
            f"bypass={proxy.get('bypass')}"
        )
    else:
        print("  (not configured; follows DSH host environment variables)")

    print("\n[Model Catalog & Visibility]")
    cached = status["cached_models"]
    visible = status["visible_models"]
    print(f"  Cached models ({len(cached)}): {', '.join(cached) if cached else '(none)'}")
    print(f"  Visible models : {', '.join(visible) if visible else '(all by default)'}")


def resolve_effective_proxy(dsh_home: Path, explicit_proxy: str | None) -> str | None:
    if explicit_proxy:
        return explicit_proxy
    proxy_data, _ = read_json_safe(dsh_home / "plugins" / "subscriptions" / "proxy.json")
    if isinstance(proxy_data, dict) and proxy_data.get("enabled") and proxy_data.get("url"):
        return str(proxy_data["url"])
    return None


def build_url_opener(proxy_url: str | None) -> urllib.request.OpenerDirector:
    handlers: list[Any] = []
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    return urllib.request.build_opener(*handlers)


def cmd_check_proxy(dsh_home: Path, explicit_proxy: str | None) -> int:
    proxy_url = resolve_effective_proxy(dsh_home, explicit_proxy)
    target = "https://auth.openai.com/.well-known/openid-configuration"
    opener = build_url_opener(proxy_url)
    req = urllib.request.Request(target, headers={"User-Agent": f"dsh-codex-helper/{__version__}"})
    print(f"Target : {target}")
    print(f"Proxy  : {proxy_url or '(direct / system env)'}")
    try:
        with opener.open(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            issuer = body.get("issuer")
            print(f"OK     : HTTP {resp.status}, issuer={issuer}")
            return 0
    except urllib.error.URLError as exc:
        print(f"FAILED : {exc}")
        return 1
    except Exception as exc:
        print(f"ERROR  : {exc}")
        return 1


# ---------------------------------------------------------------------------
# Codex OAuth 2.0 + PKCE login (compatible with dsh-plugin-subscriptions)
# ---------------------------------------------------------------------------

def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def create_pkce_pair() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def build_codex_authorize_url(redirect_uri: str, state: str, challenge: str) -> str:
    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": CODEX_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "scope": CODEX_SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "id_token_add_organizations": "true",
            "codex_cli_simplified_flow": "true",
            "originator": "codex_cli_rs",
        }
    )
    return f"{CODEX_AUTHORIZE_URL}?{params}"


def build_codex_session(tokens: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Build (account_key, session_dict) matching `dsh-plugin-subscriptions` auth.json schema."""
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    id_token = tokens.get("id_token")
    if not isinstance(access_token, str) or not access_token:
        raise RuntimeError("Codex token endpoint returned no access_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise RuntimeError("Codex token endpoint returned no refresh_token")

    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    expires_in = tokens.get("expires_in")
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        expires_at = now_ms + int(expires_in * 1000)
    else:
        exp = decode_jwt_payload(access_token).get("exp")
        if not isinstance(exp, (int, float)) or exp <= 0:
            raise RuntimeError("Codex token endpoint returned no usable expiry")
        expires_at = int(exp * 1000)

    payload = decode_jwt_payload(id_token) if isinstance(id_token, str) else {}
    auth_claim = payload.get("https://api.openai.com/auth")
    auth_claim = auth_claim if isinstance(auth_claim, dict) else {}
    profile_claim = payload.get("https://api.openai.com/profile")
    profile_claim = profile_claim if isinstance(profile_claim, dict) else {}

    account_id = auth_claim.get("chatgpt_account_id")
    if not isinstance(account_id, str) or not account_id.strip():
        raise RuntimeError("id_token missing chatgpt_account_id; account may not have a ChatGPT subscription")
    account_id = account_id.strip()

    user_id = auth_claim.get("chatgpt_user_id") or auth_claim.get("user_id")
    user_id = user_id.strip() if isinstance(user_id, str) and user_id.strip() else None

    email = payload.get("email") or profile_claim.get("email")
    email = email.strip() if isinstance(email, str) and email.strip() else None

    plan_type = auth_claim.get("chatgpt_plan_type")
    plan_type = plan_type.strip() if isinstance(plan_type, str) and plan_type.strip() else None

    if user_id:
        account_key = json.dumps([account_id, "user", user_id], separators=(",", ":"))
    elif email:
        account_key = json.dumps([account_id, "email", email.lower()], separators=(",", ":"))
    else:
        account_key = account_id

    session: dict[str, Any] = {
        "accessToken": access_token,
        "refreshToken": refresh_token,
        "expiresAt": expires_at,
        "accountId": account_id,
    }
    if isinstance(id_token, str) and id_token:
        session["idToken"] = id_token
    if email:
        session["emailAddress"] = email
    if plan_type:
        session["planType"] = plan_type

    return account_key, session


def save_codex_session(dsh_home: Path, account_key: str, session: dict[str, Any]) -> Path:
    sub_dir = dsh_home / "plugins" / "subscriptions"
    sub_dir.mkdir(parents=True, exist_ok=True)
    auth_path = sub_dir / "auth.json"
    existing, _ = read_json_safe(auth_path)
    if not isinstance(existing, dict):
        existing = {}
    codex_entry = existing.setdefault("codex", {})
    if not isinstance(codex_entry, dict):
        codex_entry = {}
        existing["codex"] = codex_entry
    accounts = codex_entry.setdefault("accounts", {})
    if not isinstance(accounts, dict):
        accounts = {}
        codex_entry["accounts"] = accounts
    accounts[account_key] = session
    codex_entry["default"] = account_key

    backup_file(auth_path)
    auth_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(auth_path, 0o600)
    except OSError:
        pass
    return auth_path


def exchange_codex_code(
    code: str, verifier: str, redirect_uri: str, proxy_url: str | None
) -> dict[str, Any]:
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": CODEX_CLIENT_ID,
            "code_verifier": verifier,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        CODEX_TOKEN_URL,
        data=form,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": f"dsh-codex-helper/{__version__}",
        },
        method="POST",
    )
    opener = build_url_opener(proxy_url)
    with opener.open(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def open_in_browser(url: str, browser: str | None) -> tuple[str | None, str | None]:
    """Try to open OAuth URL in requested browser.

    Returns `(launched_by, failure_reason)`.
    When `egolite` (default) is requested and unavailable or fails to launch,
    does NOT pop up another browser — returns `(None, reason)` so the caller
    displays the verification URL directly while keeping the callback server alive.
    """
    choice = (browser or DEFAULT_BROWSER).strip()
    key = choice.lower()

    if key in {"egolite", "ego", "ego-lite"}:
        ego = find_egolite()
        if ego["browser_exe"]:
            try:
                subprocess.Popen(
                    [ego["browser_exe"], url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                return ego["browser_exe"], None
            except OSError as exc:
                return None, f"failed to launch ego(lite): {exc}"
        if not ego["installed"]:
            print_missing_egolite_notice()
            return None, "ego(lite) is not installed"
        return None, "ego(lite) browser executable not found (only ego-browser CLI detected)"

    if key != "default":
        exe: str | None = None
        if os.name == "nt" and key in COMMON_WINDOWS_BROWSERS:
            for candidate in COMMON_WINDOWS_BROWSERS[key]:
                if candidate.is_file():
                    exe = str(candidate)
                    break
        if exe is None:
            exe = shutil.which(choice)
        if exe is None and Path(choice).is_file():
            exe = choice
        if exe:
            try:
                subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return exe, None
            except OSError as exc:
                return None, f"failed to launch {choice}: {exc}"
        return None, f"browser '{choice}' not found"

    try:
        opened = webbrowser.open(url, new=2)
    except Exception as exc:
        return None, f"failed to open system default browser: {exc}"
    if opened:
        return "system default browser", None
    return None, "system default browser did not report success"


def cmd_login(
    dsh_home: Path,
    explicit_proxy: str | None,
    browser: str | None,
    no_browser: bool,
    timeout_sec: int,
) -> int:
    proxy_url = resolve_effective_proxy(dsh_home, explicit_proxy)
    verifier, challenge = create_pkce_pair()
    state = _b64url(secrets.token_bytes(24))

    result: dict[str, str | None] = {"code": None, "error": None}
    done = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != CODEX_CALLBACK_PATH:
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [None])[0]
            got_state = (qs.get("state") or [None])[0]
            code = (qs.get("code") or [None])[0]
            if err:
                result["error"] = f"OAuth error: {err}"
            elif got_state != state:
                result["error"] = "OAuth state mismatch"
            elif not code:
                result["error"] = "Missing authorization code in callback"
            else:
                result["code"] = code

            ok = result["error"] is None
            body = OAUTH_SUCCESS_HTML if ok else f"<h1>Login failed</h1><p>{result['error']}</p>"
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            done.set()

    server: http.server.HTTPServer | None = None
    bound_port: int | None = None
    for port in CODEX_CALLBACK_PORTS:
        try:
            server = http.server.HTTPServer(("127.0.0.1", port), CallbackHandler)
            bound_port = port
            break
        except OSError:
            continue

    if server is None or bound_port is None:
        print(f"Error: Could not bind localhost callback ports {CODEX_CALLBACK_PORTS}.")
        print("Close any other running Codex/DSH OAuth login flow and try again.")
        return 1

    redirect_uri = f"http://localhost:{bound_port}{CODEX_CALLBACK_PATH}"
    auth_url = build_codex_authorize_url(redirect_uri, state, challenge)

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        print("=== Codex OAuth Login ===")
        print(f"Callback : {redirect_uri}")
        print(f"Proxy    : {proxy_url or '(direct / system env)'}")
        if no_browser:
            print("\nOpen this URL in ego(lite) or any browser to sign in:")
            print(auth_url)
            print("\nIf completing login on another machine, paste the final callback URL below")
            print("(or wait for local callback):")
            try:
                pasted = input("Callback URL (press Enter to wait locally): ").strip()
            except EOFError:
                pasted = ""
            if pasted:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
                if (qs.get("state") or [None])[0] != state:
                    print("Error: OAuth state mismatch.")
                    return 1
                result["code"] = (qs.get("code") or [None])[0]
                done.set()
        else:
            launcher, reason = open_in_browser(auth_url, browser)
            if launcher:
                print(f"Opened authorization page in: {launcher}")
                print("\nVerification URL (backup, copy if the browser window did not appear):")
                print(auth_url)
            else:
                print(f"\n[!] Could not open browser automatically ({reason}).")
                print("    Please copy and open this verification URL in ego(lite) (or any logged-in browser):")
                print(f"\n{auth_url}\n")

        print(f"\nWaiting for OAuth callback (timeout {timeout_sec}s)...")
        if not done.wait(timeout=timeout_sec):
            print("Error: Timed out waiting for OAuth callback.")
            return 1
        if result["error"]:
            print(f"Error: {result['error']}")
            return 1
        code = result["code"]
        if not code:
            print("Error: Did not receive an authorization code.")
            return 1

        print("Authorization code received. Exchanging for tokens...")
        tokens = exchange_codex_code(code, verifier, redirect_uri, proxy_url)
        account_key, session = build_codex_session(tokens)
        auth_path = save_codex_session(dsh_home, account_key, session)
        print(
            f"Success! Logged in as {session.get('emailAddress', '(unknown)')} "
            f"(plan={session.get('planType', 'unknown')})."
        )
        print(f"Saved credentials to: {auth_path} (permissions 0600)")
        print("Restart DeepSeek Harness if it is already running.")
        return 0
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"Token exchange failed: HTTP {exc.code} — {detail}")
        return 1
    except Exception as exc:
        print(f"Login failed: {exc}")
        return 1
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# Setup & upgrade
# ---------------------------------------------------------------------------

def build_setup_plan(args: argparse.Namespace, dsh_home: Path) -> dict[str, Any]:
    profiles = args.profiles or discover_profiles(dsh_home) or ["desktop"]
    cli = find_dsh_cli(args.dsh_cli)
    egolite = find_egolite()

    plan: dict[str, Any] = {
        "dsh_home": str(dsh_home),
        "dsh_cli": cli,
        "dsh_installed": bool(cli) or len(discover_profiles(dsh_home)) > 0,
        "egolite": egolite,
        "profiles": profiles,
        "install_plugin": not args.skip_install,
        "proxy_action": "skip",
        "proxy_payload": None,
        "default_model": None
        if args.skip_default_model
        else {
            "provider": "codex",
            "model": args.default_model,
            "reasoningEffort": args.reasoning_effort,
        },
        "sync_visible_models": args.sync_visible_models,
        "visible_models": args.visible_models or list(DEFAULT_VISIBLE_MODELS),
        "run_login": args.login,
        "browser": args.browser,
        "no_browser": args.no_browser,
        "login_timeout": args.login_timeout,
    }
    if args.no_proxy:
        plan["proxy_action"] = "disable"
        plan["proxy_payload"] = {
            "enabled": False,
            "url": "",
            "bypass": DEFAULT_PROXY_BYPASS,
        }
    elif args.proxy:
        plan["proxy_action"] = "enable"
        plan["proxy_payload"] = {
            "enabled": True,
            "url": args.proxy,
            "bypass": DEFAULT_PROXY_BYPASS,
        }
    return plan


def execute_setup(plan: dict[str, Any], apply: bool) -> int:
    dsh_home = Path(plan["dsh_home"])
    sub_dir = dsh_home / "plugins" / "subscriptions"
    mode = "APPLY" if apply else "DRY-RUN (pass --apply to execute)"
    print(f"=== DSH Codex Setup Plan [{mode}] ===")
    print(f"DSH Home : {dsh_home}")
    print(f"Profiles : {', '.join(plan['profiles'])}")
    print(f"Browser  : {plan['browser']} (egolite_installed={plan['egolite']['installed']})")

    if not plan["dsh_installed"] and plan["install_plugin"]:
        print_missing_dsh_notice()
        if apply:
            return 2

    if plan["browser"].lower() in {"egolite", "ego", "ego-lite"} and not plan["egolite"]["installed"]:
        print_missing_egolite_notice()

    if plan["install_plugin"]:
        cli = plan["dsh_cli"]
        for profile in plan["profiles"]:
            cmd = [cli or "dsh", "plugin", "--profile", profile, "add", PLUGIN_NAME]
            print(f"\n[1] Install plugin for profile={profile}:")
            print(f"    Command: {' '.join(cmd)}")
            if apply:
                if not cli:
                    print_missing_dsh_notice()
                    return 2
                proc = subprocess.run(cmd, check=False)
                if proc.returncode != 0:
                    print(f"    Failed with exit code {proc.returncode}")
                    return proc.returncode
    else:
        print("\n[1] Skip plugin installation (--skip-install)")

    proxy_path = sub_dir / "proxy.json"
    if plan["proxy_action"] != "skip":
        print(f"\n[2] Update plugin proxy config: {proxy_path}")
        print(f"    Payload: {json.dumps(plan['proxy_payload'], ensure_ascii=False)}")
        if apply:
            sub_dir.mkdir(parents=True, exist_ok=True)
            bak = backup_file(proxy_path)
            if bak:
                print(f"    Backup created: {bak}")
            proxy_path.write_text(
                json.dumps(plan["proxy_payload"], indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            try:
                os.chmod(proxy_path, 0o600)
            except OSError:
                pass
    else:
        print("\n[2] Keep existing proxy.json unchanged (neither --proxy nor --no-proxy specified)")

    dm = plan["default_model"]
    if dm:
        for profile in plan["profiles"]:
            patch_path = dsh_home / "profiles" / profile / "cordis.patch.yml"
            print(f"\n[3] Update default model for profile={profile}: {patch_path}")
            print(
                f"    provider={dm['provider']}, model={dm['model']}, "
                f"reasoningEffort={dm['reasoningEffort']}"
            )
            if apply:
                patch_path.parent.mkdir(parents=True, exist_ok=True)
                old_text = patch_path.read_text(encoding="utf-8") if patch_path.is_file() else ""
                bak = backup_file(patch_path)
                if bak:
                    print(f"    Backup created: {bak}")
                new_text = upsert_agent_default_model(old_text, dm["model"], dm["reasoningEffort"])
                patch_path.write_text(new_text, encoding="utf-8")
    else:
        print("\n[3] Skip default model update (--skip-default-model)")

    if plan["sync_visible_models"]:
        settings_path = sub_dir / "provider-settings.json"
        visible = plan["visible_models"]
        print(f"\n[4] Update Codex visibleModels: {settings_path}")
        print(f"    visibleModels: {', '.join(visible)}")
        if apply:
            sub_dir.mkdir(parents=True, exist_ok=True)
            existing, _ = read_json_safe(settings_path)
            if not isinstance(existing, dict):
                existing = {"providers": {}, "toolHistory": []}
            providers = existing.setdefault("providers", {})
            codex_cfg = providers.setdefault("codex", {})
            codex_cfg.setdefault("modelDisplayNames", {})
            codex_cfg.setdefault("accounts", {})
            codex_cfg["visibleModels"] = list(visible)
            codex_cfg.setdefault("contextWindows", {})
            bak = backup_file(settings_path)
            if bak:
                print(f"    Backup created: {bak}")
            settings_path.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    if plan["run_login"]:
        print(f"\n[5] Launch OAuth login for Codex via browser={plan['browser']} (--login)")
        if apply:
            explicit_proxy = (
                plan["proxy_payload"]["url"]
                if plan["proxy_action"] == "enable" and plan["proxy_payload"]
                else None
            )
            rc = cmd_login(
                dsh_home=dsh_home,
                explicit_proxy=explicit_proxy,
                browser=plan["browser"],
                no_browser=plan["no_browser"],
                timeout_sec=plan["login_timeout"],
            )
            if rc != 0:
                return rc

    print("\n=== Next Steps ===")
    if not apply:
        print("Review the plan above and re-run with --apply to execute.")
    else:
        print("1. Restart DeepSeek Harness (desktop app or `dsh web`).")
        if not plan["run_login"]:
            print(
                "2. Run `python -B setup_dsh_codex.py login` (uses ego(lite) by default) to sign in."
            )
        print("3. Run `python -B setup_dsh_codex.py status` to verify account, cached models, and default model.")
    return 0


def cmd_upgrade(dsh_home: Path, explicit_cli: str | None, profiles: list[str] | None, apply: bool) -> int:
    target_profiles = profiles or discover_profiles(dsh_home) or ["desktop"]
    cli = find_dsh_cli(explicit_cli)
    mode = "APPLY" if apply else "DRY-RUN (pass --apply to execute)"
    print(f"=== Upgrade {PLUGIN_NAME} [{mode}] ===")
    if not cli:
        print_missing_dsh_notice()
        if apply:
            return 2
    for profile in target_profiles:
        cmd = [cli or "dsh", "plugin", "--profile", profile, "update", "--latest", PLUGIN_NAME]
        print(f"  - profile={profile}: {' '.join(cmd)}")
        if apply:
            proc = subprocess.run(cmd, check=False)
            if proc.returncode != 0:
                print(f"    Failed with exit code {proc.returncode}")
                return proc.returncode
    if apply:
        print("\nRestart DeepSeek Harness for the upgraded plugin to take effect.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect, configure, login (ego(lite) by default), and upgrade Codex on DeepSeek Harness."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--dsh-home", help="DSH home directory (default: $DSH_HOME or ~/.dsh)")
    parser.add_argument("--dsh-cli", help="Explicit path to `dsh` / `dsh.cmd` executable")

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Read-only inspection of DSH, ego(lite), and Codex status")
    p_status.add_argument("--json", action="store_true", help="Emit JSON output")

    p_proxy = sub.add_parser("check-proxy", help="Test HTTP proxy connectivity to auth.openai.com")
    p_proxy.add_argument("--proxy", help="HTTP proxy URL to test (defaults to proxy.json if enabled)")

    p_login = sub.add_parser(
        "login",
        help="Run Codex OAuth 2.0 + PKCE login directly from CLI and write auth.json (defaults to ego(lite))",
    )
    p_login.add_argument("--proxy", help="HTTP proxy URL for token exchange (defaults to proxy.json)")
    p_login.add_argument(
        "--browser",
        default=DEFAULT_BROWSER,
        help=f"Browser to open: egolite (default), edge, chrome, default, or full executable path",
    )
    p_login.add_argument(
        "--no-browser",
        action="store_true",
        help="Print authorize URL instead of auto-opening a browser (supports pasting callback URL)",
    )
    p_login.add_argument("--timeout", type=int, default=180, help="Callback timeout in seconds (default: 180)")

    p_setup = sub.add_parser("setup", help="Install plugin and configure proxy/default model (dry-run by default)")
    p_setup.add_argument(
        "--profiles",
        nargs="+",
        help="Target DSH profile names (defaults to all initialized profiles under ~/.dsh/profiles)",
    )
    p_setup.add_argument(
        "--proxy",
        default=None,
        help="Enable plugin-level HTTP proxy (e.g. http://127.0.0.1:7897). Omit to keep proxy.json unchanged.",
    )
    p_setup.add_argument("--no-proxy", action="store_true", help="Disable plugin-level proxy and follow host env vars")
    p_setup.add_argument("--default-model", default=DEFAULT_MODEL, help=f"Default Codex model (default: {DEFAULT_MODEL})")
    p_setup.add_argument(
        "--reasoning-effort",
        default=DEFAULT_REASONING_EFFORT,
        help=f"Default reasoning effort (default: {DEFAULT_REASONING_EFFORT})",
    )
    p_setup.add_argument("--skip-install", action="store_true", help="Skip `dsh plugin add` step")
    p_setup.add_argument("--skip-default-model", action="store_true", help="Do not modify cordis.patch.yml")
    p_setup.add_argument(
        "--sync-visible-models",
        action="store_true",
        help="Write visibleModels list to provider-settings.json",
    )
    p_setup.add_argument(
        "--visible-models",
        nargs="+",
        help="Custom visible model IDs (used with --sync-visible-models)",
    )
    p_setup.add_argument(
        "--login",
        action="store_true",
        help="Also launch Codex OAuth login right after setup completes (uses ego(lite) by default)",
    )
    p_setup.add_argument(
        "--browser",
        default=DEFAULT_BROWSER,
        help="Browser for --login: egolite (default), edge, chrome, default, or full executable path",
    )
    p_setup.add_argument("--no-browser", action="store_true", help="Do not auto-open browser during --login")
    p_setup.add_argument("--login-timeout", type=int, default=180, help="Timeout for --login callback (default: 180)")
    p_setup.add_argument("--apply", action="store_true", help="Apply changes (dry-run if omitted)")

    p_upgrade = sub.add_parser("upgrade", help="Upgrade dsh-plugin-subscriptions to latest (dry-run by default)")
    p_upgrade.add_argument("--profiles", nargs="+", help="Target DSH profile names")
    p_upgrade.add_argument("--apply", action="store_true", help="Execute upgrade commands")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dsh_home = resolve_dsh_home(args.dsh_home)

    if args.command == "status":
        status = collect_status(dsh_home, args.dsh_cli)
        if args.json:
            print(json.dumps(status, indent=2, ensure_ascii=False))
        else:
            print_status(status)
        return 0

    if args.command == "check-proxy":
        return cmd_check_proxy(dsh_home, args.proxy)

    if args.command == "login":
        return cmd_login(
            dsh_home=dsh_home,
            explicit_proxy=args.proxy,
            browser=args.browser,
            no_browser=args.no_browser,
            timeout_sec=args.timeout,
        )

    if args.command == "setup":
        plan = build_setup_plan(args, dsh_home)
        return execute_setup(plan, apply=args.apply)

    if args.command == "upgrade":
        return cmd_upgrade(dsh_home, args.dsh_cli, args.profiles, apply=args.apply)

    return 1


if __name__ == "__main__":
    sys.exit(main())
