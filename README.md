# dsh-codex-setup

> 一键在任意电脑（Windows / macOS / Linux）的 [DeepSeek Harness (DSH)](https://github.com/deepseek-ai/deepseek-harness) 上通过 [`dsh-plugin-subscriptions`](https://github.com/V1ki/dsh-plugin-subscriptions) 接入 **ChatGPT (Codex)** 订阅的轻量级工作流与纯 Python 标准库 CLI。

无需 API Key，不依赖本地 Codex CLI 配置；支持**缺失 DSH / ego(lite) 自动提醒下载**、**只读脱敏检查**、**代理连通性探测**、**干跑预览（dry-run）**、**默认使用 [ego(lite)](https://lite.ego.app/) 浏览器发起 OAuth 登录写入凭据**、**自动备份**与**多 Profile 升级**。

---

## 工作原理

```mermaid
flowchart LR
  DSH["DeepSeek Harness<br/>(desktop / web profile)"] --> Plugin["dsh-plugin-subscriptions<br/>(id: llm-subscriptions)"]
  Plugin -->|OAuth 2.0 + PKCE<br/>localhost:1455/1457| Auth["auth.openai.com<br/>/oauth/authorize & /token"]
  Plugin -->|Bearer Token +<br/>chatgpt-account-id| Proxy["可选独立 HTTP 代理<br/>proxy.json (undici)"]
  Proxy -->|Responses API SSE| Codex["chatgpt.com/backend-api/codex/responses"]
  Plugin -.持久化凭据/缓存.-> Local["~/.dsh/plugins/subscriptions/<br/>auth.json / models.json / proxy.json"]
```

- **认证方式**：可通过本脚本 `login` 子命令（或在 DSH 的 **设置 → 订阅** 中）完成浏览器 OAuth 2.0 + PKCE 登录，凭据保存在 `~/.dsh/plugins/subscriptions/auth.json`（`desktop` 与 `web` profile 共用），Token 过期前自动刷新。
- **网络路由**：支持在 `proxy.json` 中单独指定 HTTP 代理，或跟随 DSH 宿主环境变量（`HTTP_PROXY` / `HTTPS_PROXY`）。
- **默认模型**：在对应 profile 的 `cordis.patch.yml` 中将 `agent-default-model` 指向 `provider: codex`。

---

## 快速开始

前置条件：
- Python `>= 3.10`（纯标准库，**零第三方依赖**）
- DeepSeek Harness `>= 0.2.0-rc.2`（若未安装，运行脚本会自动提醒并给出官方下载地址：`https://github.com/deepseek-ai/deepseek-harness/releases`）
- **[ego(lite)](https://lite.ego.app/) 浏览器**（默认用于 OAuth 登录，方便继承已有浏览器登录态并与 AI Agent 协同；若未安装或无法自动弹出，脚本会提醒安装并直接输出完整的 Codex 验证链接，同时保持本地回调监听）
- 可访问 `auth.openai.com` 与 `chatgpt.com` 的网络环境（或本地 HTTP 代理）

### 1. 检查当前电脑状态（只读，自动脱敏）

```bash
python -B setup_dsh_codex.py status
```

如果本机尚未安装 DeepSeek Harness，脚本会明确提示并输出下载链接；请先下载安装并启动一次 DeepSeek Harness 完成初始化，再继续下一步。

### 2. 预览配置计划（默认 dry-run，默认使用 `egolite` 浏览器）

```bash
# 如需为插件单独配置 HTTP 代理（例如 Clash 本地端口 7897）：
python -B setup_dsh_codex.py setup \
  --proxy http://127.0.0.1:7897 \
  --default-model gpt-6.1-sol \
  --reasoning-effort medium \
  --sync-visible-models \
  --login
```

> 若本机已配全局代理或直连，省略 `--proxy` 即可；`--browser` 默认为 `egolite`（也支持 `default`、`edge`、`chrome` 或任意浏览器可执行文件路径）。

### 3. 确认无误后执行（一键完成安装、配置与拉起 ego(lite) 登录）

在上一条命令末尾追加 `--apply`：

```bash
python -B setup_dsh_codex.py setup \
  --proxy http://127.0.0.1:7897 \
  --default-model gpt-6.1-sol \
  --reasoning-effort medium \
  --sync-visible-models \
  --login \
  --apply
```

执行 `--login` 时，脚本会自动监听 `localhost:1455`（或 `1457`）回调并默认拉起 **ego(lite)** 打开 OpenAI OAuth 授权页；若未安装 ego(lite) 或无法自动弹出窗口，脚本不会自作主张弹其他浏览器，而是**直接醒目打印完整验证链接**并继续等待本地回调——你复制到 ego(lite)（或任意已登录浏览器）打开并完成授权后，脚本自动换票写入 `~/.dsh/plugins/subscriptions/auth.json`（权限 `0600`），**无需再手动打开 DSH 的「设置 → 订阅 → 连接」**。最后重启 DSH 即可使用。

> 也可以随时单独运行登录命令（默认使用 ego(lite)）：
> ```bash
> python -B setup_dsh_codex.py login
> ```

---

## 命令速查

| 命令 | 说明 |
|---|---|
| `python -B setup_dsh_codex.py status [--json]` | 只读核验 DSH 与 ego(lite) 是否已安装、profile 插件版本、脱敏后的 Codex 账号状态、代理与模型列表 |
| `python -B setup_dsh_codex.py check-proxy [--proxy URL]` | 测试代理到 `https://auth.openai.com/.well-known/openid-configuration` 的连通性 |
| `python -B setup_dsh_codex.py login [--browser egolite\|default\|edge\|chrome] [--no-browser]` | 直接从 CLI 发起 Codex OAuth 2.0 + PKCE 登录并写入 `auth.json`（默认使用 ego(lite)） |
| `python -B setup_dsh_codex.py setup [选项] [--login] [--apply]` | 安装插件、配置代理、幂等更新 `cordis.patch.yml` 默认模型与可选可见模型列表 |
| `python -B setup_dsh_codex.py upgrade [--profiles ...] [--apply]` | 将指定或全部 profile 中的 `dsh-plugin-subscriptions` 升级到最新版本 |

常用选项：
- `--dsh-home <DIR>`：指定 DSH 配置目录（默认 `$DSH_HOME` 或 `~/.dsh`）。
- `--dsh-cli <PATH>`：当 `dsh` 不在系统 `PATH` 中时显式指定路径（Windows 桌面版常见为 `<安装目录>\resources\runtime\cli\bin\dsh.cmd`）。
- `--profiles desktop web`：指定要配置的 profile（默认自动探测 `~/.dsh/profiles/` 下已有 profile）。
- `--no-proxy`：关闭插件独立代理，改由 DSH 宿主环境变量控制。
- `--no-browser`：无浏览器/SSH 远程机模式，仅打印授权链接并支持粘贴回调 URL 完成换票。

完整手工操作步骤、无浏览器环境兜底与排错手册，请参阅 **[GUIDE.md](GUIDE.md)**。

---

## 安全与隐私设计

1. **严格脱敏**：`status` 命令永不输出 `accessToken`、`refreshToken`、`idToken` 或代理密码；`.gitignore` 默认忽略 `auth.json`、`proxy.json` 与备份文件。
2. **默认 Dry-Run + 改前备份**：`setup` 与 `upgrade` 默认仅打印执行计划，显式传入 `--apply` 才执行；修改配置文件前会自动生成 `.bak-<时间戳>` 备份。
3. **浏览器登录安全边界**：`login` 子命令仅负责起回调服务、拉起浏览器与回调换票，不收集账号密码，也不绕过 2FA 或人机校验；多台设备请各自完成 OAuth 登录，避免复制 `auth.json` 触发 `refresh_token_reused`。

---

## 开发与测试

```bash
python -B -m unittest discover -s . -v
```

测试全部在临时目录运行，不会读取或修改真实的 `~/.dsh` 配置。

---

## 致谢与许可

- 基于 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 与 [dsh-plugin-subscriptions](https://github.com/V1ki/dsh-plugin-subscriptions)。
- 本项目采用 [MIT License](LICENSE) 开源。
