# 手工配置与排错指南（Windows / macOS / Linux）

本文档为单文件自包含指南，无需运行脚本也可在任意新电脑上完成 DeepSeek Harness（DSH）通过 `dsh-plugin-subscriptions` 接入 ChatGPT（Codex）的全部配置。

---

## 一、前置条件

1. **DeepSeek Harness 版本**：要求 `>= 0.2.0-rc.2`（桌面版或 `dsh web` 均可）。
   - 若电脑尚未安装 DeepSeek Harness，请先从官方 Releases 下载安装：https://github.com/deepseek-ai/deepseek-harness/releases ，安装后启动一次以初始化 `~/.dsh`。
2. **推荐浏览器（ego(lite)）**：推荐安装 [ego(lite)](https://lite.ego.app/)（Windows 可直接执行 `winget install -e --id CitroLabs.EgoLite`），首次启动时导入现有浏览器登录态，脚本默认优先调用 ego(lite) 完成 OAuth 登录，也方便配合 AI Agent 自动化操作。
3. **网络环境**：可访问 `auth.openai.com` 与 `chatgpt.com`。如使用本地 HTTP 代理（例如 `http://127.0.0.1:7897`），请确认代理已开启 HTTP 混合端口（插件不支持 SOCKS 代理）。
4. **ChatGPT 订阅账号**：已开通含 Codex 额度的 ChatGPT 订阅（如 Plus / Pro / ProLite）。

---

## 二、标准接入步骤（推荐：每台设备独立 OAuth 登录）

### 第 1 步：确认 `dsh` CLI 路径

- **Windows（DSH 桌面版）**：若 `dsh` 未加入 `PATH`，通常位于安装目录下的 `resources\runtime\cli\bin\dsh.cmd`：
  ```powershell
  # 按实际安装路径修改
  $DSH_CLI = "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
  ```
- **macOS / Linux**：终端执行 `which dsh` 确认可用。

### 第 2 步：安装 `dsh-plugin-subscriptions`

按实际使用的 profile 安装（桌面版为 `desktop`，网页版为 `web`）：

**Windows PowerShell：**
```powershell
& $DSH_CLI plugin --profile desktop add dsh-plugin-subscriptions
# 若同时使用 dsh web：
& $DSH_CLI plugin --profile web add dsh-plugin-subscriptions
```

**macOS / Linux：**
```bash
dsh plugin --profile desktop add dsh-plugin-subscriptions
# 若同时使用 dsh web：
dsh plugin --profile web add dsh-plugin-subscriptions
```

### 第 3 步：配置代理（可选）

如果 DSH 宿主环境已设置全局 `HTTP_PROXY` / `HTTPS_PROXY` 或网络可直连，可跳过本步。

如需仅为订阅插件配置独立 HTTP 代理，可在重启 DSH 后进入 **设置 → 订阅 → 代理 → 配置…** 填写并测试，或直接写入 `~/.dsh/plugins/subscriptions/proxy.json`：

**Windows PowerShell：**
```powershell
$subDir = Join-Path $HOME ".dsh\plugins\subscriptions"
New-Item -ItemType Directory -Force -Path $subDir | Out-Null
@'
{
  "enabled": true,
  "url": "http://127.0.0.1:7897",
  "bypass": [
    "localhost",
    "127.0.0.1"
  ]
}
'@ | Set-Content -Path (Join-Path $subDir "proxy.json") -Encoding UTF8
```

**macOS / Linux：**
```bash
mkdir -p ~/.dsh/plugins/subscriptions
cat > ~/.dsh/plugins/subscriptions/proxy.json <<'EOF'
{
  "enabled": true,
  "url": "http://127.0.0.1:7897",
  "bypass": [
    "localhost",
    "127.0.0.1"
  ]
}
EOF
chmod 600 ~/.dsh/plugins/subscriptions/proxy.json
```

### 第 4 步：重启 DSH 并完成 Codex OAuth 登录

1. 完全退出并重新启动 DeepSeek Harness，使插件生效。
2. 打开 **设置 → 订阅**，找到 **ChatGPT (Codex)** 并点击 **连接**。
3. 在弹出的浏览器页面完成 ChatGPT 登录与授权（插件会在本地监听 `localhost:1455` 或 `1457` 的 `/auth/callback` 接收回调）。
   - **无浏览器环境（如纯 SSH 服务器）**：展开页面上的手动兜底选项，将授权 URL 复制到有浏览器的电脑完成登录，待跳转到 `http://localhost:1455/auth/callback?...` 后把浏览器地址栏完整 URL 粘贴回 DSH 即可。
4. 登录成功后，凭据会自动写入 `~/.dsh/plugins/subscriptions/auth.json`（权限 `0600`），并自动从 `https://chatgpt.com/backend-api/codex/models` 拉取模型目录缓存至 `models.json`。

### 第 5 步：设置默认模型与可见模型（可选）

若希望新建会话默认使用 Codex，在 `~/.dsh/profiles/<profile>/cordis.patch.yml` 中添加或更新：

```yaml
- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: codex
    model: gpt-6.1-sol
    reasoningEffort: medium
```

如需精简模型列表，可在 **设置 → 订阅 → Codex → 编辑模型列表** 中勾选常用模型并保存。

---

## 三、关于跨设备复制 `auth.json` 的说明

不建议多台电脑长期共用同一份 `~/.dsh/plugins/subscriptions/auth.json`。OpenAI 的 `refreshToken` 会在自动续期时轮换，一台电脑刷新后可能导致另一台电脑的旧 `refreshToken` 报 `refresh_token_reused` / `invalid_grant`。

每台设备按第二节独立完成一次浏览器 OAuth 登录是最稳妥的做法。

---

## 四、升级与常见排错

- **升级插件**：
  ```bash
  dsh plugin --profile desktop update --latest dsh-plugin-subscriptions
  ```
  升级后务必**重启 DSH**。
- **模型选择器看不到 Codex**：确认已重启 DSH、已在 **设置 → 订阅** 登录成功，且未在 **编辑模型列表** 中隐藏全部模型。
- **OAuth 回调超时或端口占用**：Codex 登录默认监听 `localhost:1455` / `1457`。若同时运行了其他工具的 OAuth 登录，请先结束对方或使用页面上的手动粘贴回调 URL 兜底。
- **代理连接失败**：确认代理软件已运行、端口与 `proxy.json` 一致，且协议为 `http://` 而非 `socks5://`。可使用 `python -B setup_dsh_codex.py check-proxy` 快速排查。
- **报 `401` 或 `refresh_token_reused`**：在 **设置 → 订阅** 退出当前 Codex 账号并重新登录即可。
