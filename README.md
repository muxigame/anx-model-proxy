# anx-model-proxy

Agent Nexus 插件：多账号模型反向代理与负载均衡池（Codex / Claude Code / Gemini CLI）。

## 功能
- **多账号池**：支持 Codex (OpenAI)、Claude Code (Anthropic)、Gemini CLI (Google) 账号管理，兼容 `email----password----2fa_key----接码URL`、CSV、JSON 批量导入。
- **内部自动登录**：支持 2FA TOTP 自动算码、邮箱接码地址自动轮询（兼容 JSON 与 HTML 邮件正文）、CDP 独立浏览器隔离（通过 `LocalProxyBridge` 锁定出口 IP，防本机 IP / DNS / WebRTC 泄漏）。
- **上游负载均衡池**：支持直连、Oxylabs 住宅粘性会话、Oxylabs 独享 ISP 端口段，以及多公网 IP 服务器自动探测与源 IP 轮询绑定（`local_ip_pool`）。
- **合并反向代理 API 节点**：统一暴露 `/v1/models`、`/v1/responses`、`/v1/chat/completions`、`/v1/messages`、`/v1beta/models/*`，自动续期 Token、按剩余配额负载均衡与 429/5xx 故障转移。

## 安装（客户端与网关均支持 Git URL 安装）

```bash
# 客户端本机命令行安装
anx plugin install https://github.com/muxigame/anx-model-proxy.git

# 或在 Agent Nexus 客户端 / 云端网关控制台「连接器 → 从 Git URL 安装」填入：
# https://github.com/muxigame/anx-model-proxy.git
```
