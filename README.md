# dsh-codex-setup

> 一键在任意电脑（Windows / macOS / Linux）的 [DeepSeek Harness (DSH)](https://github.com/deepseek-ai/deepseek-harness) 上通过 [`dsh-plugin-subscriptions`](https://github.com/V1ki/dsh-plugin-subscriptions) 接入 **ChatGPT (Codex)** 订阅的轻量级工作流与纯 Python 标准库 CLI。

无需 API Key，不依赖本地 Codex CLI 配置；支持**只读脱敏检查**、**代理连通性探测**、**干跑预览（dry-run）**、**自动备份**与**多 Profile 一键配置/升级**。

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

- **认证方式**：在 DSH 的 **设置 → 订阅** 中完成浏览器 OAuth 2.0 + PKCE 登录，凭据保存在 `~/.dsh/plugins/subscriptions/auth.json`（`desktop` 与 `web` profile 共用），Token 过期前自动刷新。
- **网络路由**：支持在 `proxy.json` 中单独指定 HTTP 代理，或跟随 DSH 宿主环境变量（`HTTP_PROXY` / `HTTPS_PROXY`）。
- **默认模型**：在对应 profile 的 `cordis.patch.yml` 中将 `agent-default-model` 指向 `provider: codex`。

---

## 快速开始

前置条件：
- Python `>= 3.10`（纯标准库，**零第三方依赖**）
- DeepSeek Harness `>= 0.2.0-rc.2`
- 可访问 `auth.openai.com` 与 `chatgpt.com` 的网络环境（或本地 HTTP 代理）

### 1. 检查当前电脑状态（只读，自动脱敏）

```bash
python -B setup_dsh_codex.py status
```

### 2. 预览配置计划（默认 dry-run，不修改任何文件）

```bash
# 如需为插件单独配置 HTTP 代理（例如 Clash 本地端口 7897）：
python -B setup_dsh_codex.py setup \
  --proxy http://127.0.0.1:7897 \
  --default-model gpt-6.1-sol \
  --reasoning-effort medium \
  --sync-visible-models

# 若本机已配全局代理或直连，省略 --proxy 即可：
python -B setup_dsh_codex.py setup --default-model gpt-6.1-sol --reasoning-effort medium
```

### 3. 确认无误后执行（修改前自动备份原配置）

在上一条命令末尾追加 `--apply`：

```bash
python -B setup_dsh_codex.py setup \
  --proxy http://127.0.0.1:7897 \
  --default-model gpt-6.1-sol \
  --reasoning-effort medium \
  --sync-visible-models \
  --apply
```

### 4. 重启 DSH 并完成浏览器 OAuth 登录

1. 完全退出并重新启动 DeepSeek Harness（桌面版或 `dsh web`）。
2. 打开 **设置 → 订阅**，在 **ChatGPT (Codex)** 处点击 **连接** 完成浏览器登录。
3. 再次运行 `python -B setup_dsh_codex.py status` 确认账号、模型缓存与默认模型均已生效。

---

## 命令速查

| 命令 | 说明 |
|---|---|
| `python -B setup_dsh_codex.py status [--json]` | 只读核验 DSH CLI、profile 插件版本、脱敏后的 Codex 账号状态、代理与模型列表 |
| `python -B setup_dsh_codex.py check-proxy [--proxy URL]` | 测试代理到 `https://auth.openai.com/.well-known/openid-configuration` 的连通性 |
| `python -B setup_dsh_codex.py setup [选项] [--apply]` | 安装插件、配置代理、幂等更新 `cordis.patch.yml` 默认模型与可选可见模型列表 |
| `python -B setup_dsh_codex.py upgrade [--profiles ...] [--apply]` | 将指定或全部 profile 中的 `dsh-plugin-subscriptions` 升级到最新版本 |

常用选项：
- `--dsh-home <DIR>`：指定 DSH 配置目录（默认 `$DSH_HOME` 或 `~/.dsh`）。
- `--dsh-cli <PATH>`：当 `dsh` 不在系统 `PATH` 中时显式指定路径（Windows 桌面版常见为 `<安装目录>\resources\runtime\cli\bin\dsh.cmd`）。
- `--profiles desktop web`：指定要配置的 profile（默认自动探测 `~/.dsh/profiles/` 下已有 profile）。
- `--no-proxy`：关闭插件独立代理，改由 DSH 宿主环境变量控制。
- `--skip-install` / `--skip-default-model`：按需跳过插件安装或默认模型写入。

完整手工操作步骤、无浏览器环境兜底与排错手册，请参阅 **[GUIDE.md](GUIDE.md)**。

---

## 安全与隐私设计

1. **严格脱敏**：`status` 命令永不输出 `accessToken`、`refreshToken`、`idToken` 或代理密码；`.gitignore` 默认忽略 `auth.json`、`proxy.json` 与备份文件。
2. **默认 Dry-Run + 改前备份**：`setup` 与 `upgrade` 默认仅打印执行计划，显式传入 `--apply` 才执行；修改配置文件前会自动生成 `.bak-<时间戳>` 备份。
3. **独立 OAuth 优先**：多台设备请各自走浏览器 OAuth 登录，避免复制同一份 `auth.json` 触发 OpenAI `refresh_token_reused` 冲突。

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
