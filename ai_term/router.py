"""意图路由：自动识别输入是 Shell 命令还是自然语言。

对标 Workbench CLI 的「自动识别 Shell 命令与自然语言指令」能力：
输入 ls、cd、git status 时直接执行，不触发 LLM 对话；
输入「帮我看看磁盘」这类自然语言时才走 Agent 规划。
"""

import re

# 常见命令开头（第一token）
COMMAND_STARTS = {
    "ls", "cd", "pwd", "cat", "echo", "git", "python", "python3", "pip", "node",
    "npm", "curl", "wget", "ssh", "scp", "docker", "kubectl", "systemctl",
    "ps", "top", "df", "du", "free", "find", "grep", "awk", "sed", "head",
    "tail", "mkdir", "touch", "cp", "mv", "rm", "chmod", "chown", "tar",
    "zip", "unzip", "mysql", "redis-cli", "nginx", "make", "cmake", "mvn",
    "gradle", "java", "javac", "go", "cargo", "sudo", "apt", "yum", "brew",
    "dir", "type", "copy", "del", "md", "rd", "schtasks", "tasklist",
}

# Windows PowerShell 特有
PS_STARTS = {"Get-", "Set-", "New-", "Remove-", "Start-", "Stop-", "Test-", "Write-"}

# 自然语言特征词（中文问句、请求动词）
NL_PATTERNS = [
    r"帮我", r"请", r"怎么", r"如何", r"什么", r"为什么", r"是否", r"能不能",
    r"帮我看看", r"分析", r"检查", r"安装", r"配置", r"解决", r"查询一下",
]


def classify(text: str, os_name: str) -> str:
    """返回 'command' 或 'natural'。"""
    stripped = text.strip()
    if not stripped:
        return "natural"

    first = stripped.split()[0].lower()

    # Windows 路径开头（如 D:/xxx）视为命令
    if re.match(r"^[a-zA-Z]:[\\/]", stripped):
        return "command"

    # 明确的命令开头
    if first in COMMAND_STARTS:
        return "command"

    # PowerShell cmdlet
    if os_name == "windows" and any(stripped.startswith(p) for p in PS_STARTS):
        return "command"

    # 含常见 shell 操作符且无中文
    if re.search(r"[|><&;]", stripped) and not re.search(r"[\u4e00-\u9fff]", stripped):
        return "command"

    # 中文自然语言特征
    if re.search(r"[\u4e00-\u9fff]", stripped):
        return "natural"

    # 英文问句
    if stripped.lower().startswith(("how ", "what ", "why ", "please ", "can you ", "install ")):
        return "natural"

    # 其余英文短词，可能是命令
    return "command" if len(stripped.split()) <= 3 else "natural"
