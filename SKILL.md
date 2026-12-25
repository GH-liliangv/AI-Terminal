---
name: li-liang-ai-terminal
description: 自然语言驱动的智能终端，支持本机、SSH 远程、阿里云 Workbench 免公网 ECS 三种执行模式。用于将自然语言运维需求拆解为命令、执行前人工审查、结构化 JSON 输出与退出码透传。当用户要求"用终端管理服务器/查看磁盘/部署应用/传输文件"时使用。
---

# LI LIANG - AI Terminal Skill

本 Skill 让 Agent 通过 `python main.py` 调用终端能力。工具位于工作区 `ai-terminal/` 目录。

## 何时使用

- 用户用自然语言描述运维或本机操作需求（"看看磁盘"、"部署到服务器"）。
- 用户要求查询 ECS 实例、在 ECS 上执行命令、上传/下载文件。
- 用户需要把命令执行结果交给其他程序消费（JSON 输出）。

## 前置检查

1. 确认工作目录为 `ai-terminal/`（含 `main.py`）。
2. 自然语言模式需要 DeepSeek Key：检查 `config.json` 的 `llm.api_key` 或环境变量 `DEEPSEEK_API_KEY`。未配置时**命令直执与子命令仍可用**，但自然语言规划不可用。
3. Workbench 模式需要先安装官方 CLI（`workbench version` 可验证）并配置凭证（`workbench config`），同时 `config.json` 填写 `workbench.instance_id`。

## 命令参考

全局参数：`--mode local|ssh|workbench`、`--json`（或 `--output json`）、`--yes`、`--config`、`--region`、`--status`。

| 调用 | 用途 |
|------|------|
| `python main.py "自然语言需求"` | AI 拆解任务并逐步执行（默认需人工确认） |
| `python main.py "df -h"` | 识别为命令，直接执行，不调用 LLM |
| `python main.py exec "命令"` | 显式执行命令（推荐 Agent 使用，语义明确） |
| `python main.py list --mode workbench` | 查询 ECS 实例列表 |
| `python main.py upload <本地> <远程> --mode workbench` | 上传文件（OSS 中转） |
| `python main.py download <远程> <本地> --mode workbench` | 下载文件（OSS 中转） |
| `python main.py session list\|close --mode workbench` | 会话诊断/清理 |
| `python main.py explain "命令" "输出"` | 解释命令及输出 |

## 标准工作流

### 诊断类（只读）

```bash
python main.py --mode workbench --output json "检查磁盘和内存使用情况"
```

解析返回的 `steps[].output` 与 `answer`，向用户汇总关键指标。退出码 0 表示全部步骤成功。

### 部署类（写入）

```bash
python main.py upload ./app.jar /opt/app/app.jar --mode workbench --output json
python main.py exec "cd /opt/app && ./deploy.sh" --mode workbench --output json
python main.py exec "curl -s http://localhost:8080/health" --mode workbench --output json
```

每一步检查退出码；非 0 立即停止并向用户报告，不要盲目继续。

### 不可重试错误

若返回的 `message` 含以下内容，**立即向用户报错，禁止自动重试或循环**：

- `InvalidAccessKeyId.NotFound` / `IncompleteSignature`（凭证错误）
- `InvalidParameter.InstanceId`（实例不存在）
- `NoPermission` / `profile not found`（权限或 Profile 错误）
- `CloudAssistantNotRunning`（云助手未运行）
- `command not found`（workbench 未安装）

工具本身已内置该防护，Agent 侧也应遵守，避免反复重试创建大量会话。

## 输出协议

成功（JSON）：
```json
{"ok": true, "exit_code": 0, "output": "...", "stderr": "", "understood": "...", "steps": [], "answer": "..."}
```

失败（JSON）：
```json
{"ok": false, "code": 1, "message": "...", "exit_code": 1, "blocked": false, "steps": []}
```

`exit_code` 同时作为进程退出码透传，可直接用 `$?` / `$LASTEXITCODE` 判断。

## 安全规则

1. **保持 HITL**：除非用户明确授权，不要加 `--yes`。工具会在每条命令执行前展示并等待确认。
2. **危险命令**：`rm -rf /`、`mkfs`、`dd if=` 等被硬拦截，即使 `--yes` 也不放行；不要尝试绕过。
3. **敏感信息**：输出中的 API Key、Token、password 自动脱敏；不要把密钥贴进对话。
4. **最小权限**：Workbench 凭证必须使用最小权限 RAM 用户，不要用主账号 AK。
5. **无状态执行**：远程 `exec` 每次独立环境，不继承目录与环境变量；连续操作用 `&&` 写在同一条命令里。
6. **执行前审查**：AI 生成的命令先向用户展示，确认语义无误再执行。

## 故障排查

| 现象 | 处理 |
|------|------|
| `未找到 workbench 命令` | 安装 CLI 并重开终端；或用绝对路径配置 `workbench.binary` |
| `未配置 workbench.instance_id` | 在 `config.json` 填写或设 `WORKBENCH_INSTANCE_ID` |
| `list` 报地域错误 | 加 `--region cn-hangzhou`（list 必须显式指定地域） |
| `未配置 DeepSeek API Key` | 自然语言功能不可用；命令直执不受影响，填 Key 后恢复 |
| 会话被占用 | 用官方 `workbench connect --new`，或 `session close --all` 清理 |
