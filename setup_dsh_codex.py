#!/usr/bin/env python3
"""DSH (DeepSeek Harness) Codex integration helper via `dsh-plugin-subscriptions`.

Pure Python standard-library CLI (Python 3.10+, zero third-party dependencies).
Works on Windows, macOS, and Linux.
All mutating subcommands (`setup`, `upgrade`) default to dry-run preview mode;
pass `--apply` to perform actual changes (existing config files are backed up first).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

__version__ = "0.1.0"

PLUGIN_NAME = "dsh-plugin-subscriptions"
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

COMMON_WINDOWS_DSH_CLI_PATHS = [
    Path.home() / r"AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd",
    Path(r"C:\Program Files\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
    Path(r"D:\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
]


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
        "dsh_cli": find_dsh_cli(explicit_cli),
        "profiles": profile_infos,
        "auth": inspect_codex_auth(dsh_home),
        "proxy": proxy_safe,
        "proxy_error": proxy_err,
        "cached_models": codex_models,
        "visible_models": visible_models,
    }


def print_status(status: dict[str, Any]) -> None:
    print(f"DSH Home : {status['dsh_home']}")
    print(f"DSH CLI  : {status['dsh_cli'] or '(not detected; specify with --dsh-cli)'}")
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


def cmd_check_proxy(dsh_home: Path, explicit_proxy: str | None) -> int:
    proxy_url = explicit_proxy
    if not proxy_url:
        proxy_data, _ = read_json_safe(dsh_home / "plugins" / "subscriptions" / "proxy.json")
        if isinstance(proxy_data, dict) and proxy_data.get("enabled"):
            proxy_url = proxy_data.get("url")

    target = "https://auth.openai.com/.well-known/openid-configuration"
    handlers: list[Any] = []
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    opener = urllib.request.build_opener(*handlers)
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


def build_setup_plan(args: argparse.Namespace, dsh_home: Path) -> dict[str, Any]:
    profiles = args.profiles or discover_profiles(dsh_home) or ["desktop"]
    cli = find_dsh_cli(args.dsh_cli)

    plan: dict[str, Any] = {
        "dsh_home": str(dsh_home),
        "dsh_cli": cli,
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

    if plan["install_plugin"]:
        cli = plan["dsh_cli"]
        for profile in plan["profiles"]:
            cmd = [cli or "dsh", "plugin", "--profile", profile, "add", PLUGIN_NAME]
            print(f"\n[1] Install plugin for profile={profile}:")
            print(f"    Command: {' '.join(cmd)}")
            if apply:
                if not cli:
                    print("    Error: dsh CLI not found. Specify --dsh-cli or use --skip-install.")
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

    print("\n=== Next Steps ===")
    if not apply:
        print("Review the plan above and re-run with --apply to execute.")
    else:
        print("1. Restart DeepSeek Harness (desktop app or `dsh web`).")
        print("2. Open Settings -> Subscriptions -> ChatGPT (Codex) -> Connect and complete OAuth login.")
        print("3. Run `python setup_dsh_codex.py status` to verify account, cached models, and default model.")
    return 0


def cmd_upgrade(dsh_home: Path, explicit_cli: str | None, profiles: list[str] | None, apply: bool) -> int:
    target_profiles = profiles or discover_profiles(dsh_home) or ["desktop"]
    cli = find_dsh_cli(explicit_cli)
    mode = "APPLY" if apply else "DRY-RUN (pass --apply to execute)"
    print(f"=== Upgrade {PLUGIN_NAME} [{mode}] ===")
    for profile in target_profiles:
        cmd = [cli or "dsh", "plugin", "--profile", profile, "update", "--latest", PLUGIN_NAME]
        print(f"  - profile={profile}: {' '.join(cmd)}")
        if apply:
            if not cli:
                print("    Error: dsh CLI not found. Specify --dsh-cli.")
                return 2
            proc = subprocess.run(cmd, check=False)
            if proc.returncode != 0:
                print(f"    Failed with exit code {proc.returncode}")
                return proc.returncode
    if apply:
        print("\nRestart DeepSeek Harness for the upgraded plugin to take effect.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect, configure, and upgrade Codex integration on DeepSeek Harness via dsh-plugin-subscriptions."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--dsh-home", help="DSH home directory (default: $DSH_HOME or ~/.dsh)")
    parser.add_argument("--dsh-cli", help="Explicit path to `dsh` / `dsh.cmd` executable")

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Read-only inspection of DSH Codex status (tokens redacted)")
    p_status.add_argument("--json", action="store_true", help="Emit JSON output")

    p_proxy = sub.add_parser("check-proxy", help="Test HTTP proxy connectivity to auth.openai.com")
    p_proxy.add_argument("--proxy", help="HTTP proxy URL to test (defaults to proxy.json if enabled)")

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

    if args.command == "setup":
        plan = build_setup_plan(args, dsh_home)
        return execute_setup(plan, apply=args.apply)

    if args.command == "upgrade":
        return cmd_upgrade(dsh_home, args.dsh_cli, args.profiles, apply=args.apply)

    return 1


if __name__ == "__main__":
    sys.exit(main())
