"""安全审查：危险命令拦截与敏感信息脱敏。"""

import re

# 阻断级：绝不执行
BLOCKED = [
    r"rm\s+-rf\s+/(?:\s|$)",
    r"rm\s+-rf\s+\*(?:\s|$)",
    r"mkfs",
    r"dd\s+if=",
    r":\(\)\{",           # fork bomb
    r"chmod\s+-R\s+777\s+/",
    r"shutdown\s+-h",
    r"format\s+[a-zA-Z]:",
    r"del\s+/f\s+/s\s+[a-zA-Z]:\\",
]

# 需确认级：高影响操作
CONFIRM = [
    r"^rm\s", r"^rmdir\s", r"^del\s", r"^rd\s",
    r"^mv\s", r"^move\s",
    r"^kill\b", r"^taskkill\b", r"^pkill\b",
    r"^reboot\b", r"^shutdown\b",
    r"^systemctl\b", r"^service\b",
    r"docker\s+(rm|stop|kill|system prune)",
    r"^drop\s+database", r"^truncate\b",
]

# 敏感信息脱敏规则
SECRET_PATTERNS = [
    (r"(sk-[a-zA-Z0-9]{8})[a-zA-Z0-9]+", r"\1***"),
    (r"(Bearer\s+)[a-zA-Z0-9._-]{8,}", r"\1***"),
    (r"(password[\"'\s:=]+)[^\s\"',}]{4,}", r"\1***", re.I),
    (r"(api[_-]?key[\"'\s:=]+)[^\s\"',}]{4,}", r"\1***", re.I),
]


class Risk:
    BLOCK = "block"
    CONFIRM = "confirm"
    LOW = "low"


def assess(command: str, extra_blocked: list[str] | None = None,
           extra_confirm: list[str] | None = None) -> str:
    """评估命令风险等级。"""
    cmd = command.strip()
    for pattern in BLOCKED + (extra_blocked or []):
        if re.search(pattern, cmd, re.I):
            return Risk.BLOCK
    for pattern in CONFIRM + (extra_confirm or []):
        if re.search(pattern, cmd, re.I):
            return Risk.CONFIRM
    return Risk.LOW


def sanitize(text: str) -> str:
    """脱敏输出中的密钥、Token、密码。"""
    for item in SECRET_PATTERNS:
        pattern, repl = item[0], item[1]
        flags = item[2] if len(item) > 2 else 0
        text = re.sub(pattern, repl, text, flags=flags)
    return text
