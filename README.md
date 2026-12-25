# LI LIANG - AI Terminal

自然语言驱动的智能终端，对标阿里云 ECS Workbench CLI 的 Agent 模式。用一句话描述需求，AI 自动拆解为可执行命令，经你审查后执行。**三种执行模式**：本机、SSH 远程、阿里云 Workbench 免公网通道。模型采用 DeepSeek（OpenAI 兼容接口）。

> v1.1.0 进化要点：对齐 Workbench CLI 的**子命令体系**、**结构化 JSON 输出**、**退出码透传**、**不可重试错误防护**，并新增 Workbench 执行后端。

## 三种执行模式

| 模式 | 参数 | 操作对象 | 前置条件 |
|------|------|----------|----------|
| 本机 | `--mode local`（默认） | 当前 Windows/Linux 电脑 | 无 |
| SSH 远程 | `--mode ssh` | 有公网 IP 的服务器 | 密钥或 sshpass |
| Workbench | `--mode workbench` | 阿里云 ECS（**无需公网 IP**） | 安装 workbench CLI + 最小权限 AK |

Workbench 模式的能力来自阿里云官方通道：交互式登录不在本工具范围（请用 `workbench connect`），但 `exec` / `list` / `upload` / `download` / `session` 全部可用，且原生支持 JSON 消费。

## 核心能力

| 能力 | 说明 |
|------|------|
| 意图自动识别 | 输入 `df -h` 直接执行；输入「看看磁盘」才走 AI 规划 |
| 任务拆解 | 自然语言需求 → 多步 Shell 命令序列 |
| 动态流程调整 | 命令失败时把结果反馈给 AI，自动重规划后续步骤 |
| 不可重试错误防护 | 认证失败、实例不存在、云助手未运行等立即上报，不再循环重试 |
| 执行前审查 | 每条命令显示目的与风险等级，人工确认（可 `--yes` 跳过） |
| 安全拦截 | 阻断 `rm -rf /`、`mkfs` 等毁灭性命令；敏感信息脱敏 |
| 退出码透传 | 远程命令退出码即进程退出码，脚本可直接判断成败 |
| 结构化输出 | `--json` / `--output json` 输出，供其他 Agent 链式调用 |
| 子命令体系 | `exec` / `list` / `upload` / `download` / `session` / `version` / `help` / `explain` |
| 斜杠命令 | 交互模式支持 `/new` `/clear` `/help` `/mode` `/json` `/exit` |
| 多轮上下文 | 交互模式保留对话历史，支持连续追问 |

## 快速开始

### 1. 配置 LLM

**源码运行（Windows）：**

```bash
cd "E:\你的项目目录"
Copy-Item config.example.json config.json
```

编辑 `config.json`，填入 DeepSeek API Key（[platform.deepseek.com](https://platform.deepseek.com)）：

```json
{
  "llm": {
    "api_key": "sk-<YOUR_API_KEY>",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-chat"
  }
}
```

也可用环境变量，优先级高于配置文件：

```bash
export DEEPSEEK_API_KEY=sk-你的真实Key   # PowerShell: $env:DEEPSEEK_API_KEY="sk-..."
```

### Windows 可执行文件下载

在 [Releases](https://github.com/GH-liliangv/AI-Terminal/releases) 下载最新的
`AI-Terminal-Windows-x64.zip`，解压后：

1. 双击 `Start-AI-Terminal.bat`（推荐）
2. 首次启动会询问“是否启用自然语言处理？”
3. 选择否：直接进入交互终端，可执行本机和远程 Shell 命令
4. 选择是：依次输入 API 地址和 API Key；无需安装 Python 或 PyCharm

启动后也可以直接运行：

```powershell
.\AI-Terminal.exe "查看当前磁盘使用情况"
```

可执行文件会优先读取与它位于同一目录的 `config.json`。

### 2. 运行

```bash
# 自然语言任务
python main.py "查看当前磁盘使用情况"

# 命令直执（自动识别，不调用 AI）
python main.py "df -h"

# 显式子命令
python main.py exec "df -h"
python main.py help

# 交互模式
python main.py

# 结构化输出（两种写法等价）
python main.py --json "检查磁盘"
python main.py --output json "检查磁盘"

# 免确认（危险命令仍拦截）
python main.py --yes "清理临时文件"

# 解释命令输出
python main.py explain "df -h" "Filesystem Size Used ..."
```

## Workbench 模式接入（免公网 ECS）

### 步骤一：安装 CLI

```powershell
# Windows PowerShell
irm https://workbench-cli.oss-cn-hangzhou.aliyuncs.com/install.ps1 | iex
```

```bash
# Linux / macOS
curl -fsSL https://workbench-cli.oss-cn-hangzhou.aliyuncs.com/install.sh | bash
```

验证：`workbench version`。若提示 `command not found`，重开终端让 PATH 生效。

### 步骤二：准备最小权限 RAM 用户（不要用主账号 AK）

在 RAM 控制台创建用户 → 创建自定义策略（脚本编辑，贴入下方 JSON）→ 授权 → 为该用户创建 AccessKey。

```json
{
  "Version": "1",
  "Statement": [
    { "Effect": "Allow", "Action": ["ecs-workbench:*"], "Resource": "*" },
    { "Effect": "Allow", "Action": [
        "ecs:DescribeInstances",
        "ecs:DescribeCloudAssistantStatus",
        "ecs:StartTerminalSession"
      ], "Resource": "*" },
    { "Effect": "Allow", "Action": "ram:CreateServiceLinkedRole", "Resource": "*",
      "Condition": { "StringEquals": { "ram:ServiceName": "workbench.ecs.aliyuncs.com" } } }
  ]
}
```

> AccessKey Secret 只在创建时显示一次，立即保存到密钥管理器。生产环境建议改用 `RamRoleArn` 模式自动刷新凭证。

### 步骤三：配置凭证

```bash
workbench config
# 按提示输入 AccessKey ID / Secret，凭证保存在 ~/.workbench/config.json（权限 0600）
workbench list ecs -r cn-hangzhou    # 验证链路
```

### 步骤四：填本工具配置

```json
{
  "workbench": {
    "binary": "workbench",
    "instance_id": "i-bp1a2b3c4d5e6f",
    "region": "cn-hangzhou",
    "profile": ""
  }
}
```

也可用环境变量：`WORKBENCH_INSTANCE_ID`、`WORKBENCH_BINARY`。

### 步骤五：使用

```bash
# 查询实例（list 必须指定地域，可用 --region 临时覆盖）
python main.py list --mode workbench --region cn-hangzhou

# 远程执行，退出码透传
python main.py exec "df -h" --mode workbench

# 自然语言，AI 自动拆解后在 ECS 执行
python main.py --mode workbench "看看磁盘够不够用"

# 文件传输（经 OSS 中转，无需公网 IP / scp）
python main.py upload ./app.jar /opt/app/ --mode workbench
python main.py download /var/log/app.log ./ --mode workbench

# 会话诊断
python main.py session list --mode workbench
```

**限制**：Workbench CLI 仅支持连接 Linux 实例，目标实例需安装并运行云助手 Agent；本机需能访问 `*.aliyuncs.com`。

## JSON 输出协议（Agent 友好）

对齐 Workbench CLI 的 `{output, stderr, exit_code}` 与 `{code, message}` 契约：

成功：
```json
{
  "ok": true,
  "exit_code": 0,
  "output": "Filesystem ...",
  "stderr": "",
  "understood": "查看当前磁盘使用情况",
  "risk": "low",
  "blocked": false,
  "steps": [ { "command": "df -h", "output": "...", "exit_code": 0, "mode": "workbench" } ],
  "answer": "已完成 1/1 步。"
}
```

失败：
```json
{
  "ok": false,
  "code": 1,
  "message": "命令被安全策略拦截：rm -rf /",
  "exit_code": 1,
  "understood": "危险命令，已拦截",
  "blocked": true,
  "steps": [],
  "answer": "命令被安全策略拦截：rm -rf /"
}
```

**退出码**：`exec` 透传远程命令的退出码（远程 `exit 42` → 本进程 `exit 42`）；参数错误为 `2`，安全拦截为 `1`。脚本可直接用 `$?` / `$LASTEXITCODE` 判断成败。

## 交互模式斜杠命令

```
li-liang-ai (local)> /help
/new      清空对话上下文
/clear    清屏
/help     显示帮助
/mode     查看或切换执行模式（local / ssh / workbench）
/json     切换 JSON 输出
/exit     退出
```

## 安全设计

- **阻断级**：`rm -rf /`、`mkfs`、`dd if=`、`format C:` 等直接拒绝，`--yes` 也不放行。
- **确认级**：`rm`、`mv`、`kill`、`reboot`、`systemctl`、`docker rm` 等需人工确认（HITL）。
- **脱敏**：输出中的 API Key、Bearer Token、password 自动打码。
- **防循环重试**：认证失败、实例不存在、云助手未运行等不可重试错误命中即停止，避免创建大量会话。
- **超时**：默认 120 秒，可在 `config.json` 调整 `agent.command_timeout`。

## 项目结构

```
ai-terminal/
├── main.py                 # CLI 入口、子命令分派、退出码透传
├── config.example.json     # 配置模板
├── config.json             # 你的配置（需创建）
├── requirements.txt        # 零第三方依赖
├── SKILL.md                # 供其他 Agent 加载的能力说明
└── ai_term/
    ├── config.py           # 配置加载（含环境变量覆盖）
    ├── llm.py              # DeepSeek 客户端 + 系统提示词
    ├── router.py           # 命令/自然语言意图识别
    ├── safety.py           # 危险命令拦截 + 脱敏
    ├── executor.py         # 本地/SSH 双执行器
    ├── workbench.py        # Workbench 执行后端（新增）
    └── agent.py            # ReAct 主循环 + 不可重试错误防护
```

## 与官方 Workbench CLI 的差异

| 维度 | 官方 Workbench CLI | 本工具 |
|------|-------------------|--------|
| 运行宿主 | Linux/macOS/Windows | 同左，且本机模式可操作 Windows |
| 目标实例 | 仅 Linux ECS | 同左；另有 SSH 模式可连任意主机 |
| 交互式 PTY | `workbench connect` 支持 | 不支持，请用官方 CLI |
| Agent 能力 | 会话内 `/agent` | 命令行自然语言规划 + 多轮上下文 |
| 凭证 | AK/StsToken/RamRoleArn 等 7 种 | 复用 workbench config，不重复实现 |
| JSON/退出码 | 支持 | 对齐支持 |

## 注意事项

- AI 生成的命令仅供参考，执行前务必审查——尤其涉及删除、覆盖、服务操作时。
- 首次使用建议不加 `--yes`，熟悉风险提示后再决定。
- Workbench 模式依赖官方 CLI 与云助手 Agent；`workbench` 未安装或实例 ID 未配置时会给出明确指引，不会静默失败。
- DeepSeek `deepseek-chat` 为通用对话模型；如需更强推理可在 `config.json` 改 `deepseek-reasoner`。
