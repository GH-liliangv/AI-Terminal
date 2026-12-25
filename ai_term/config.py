"""配置加载模块：读取 config.json，提供默认值与环境变量覆盖。"""

import json
import os
import sys
from pathlib import Path

DEFAULTS = {
    "llm": {
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "temperature": 0.1,
        "timeout": 60,
    },
    "ssh": {
        "host": "",
        "port": 22,
        "user": "root",
        "password": "",
        "key_path": "",
        "connect_timeout": 15,
    },
    "workbench": {
        "binary": "workbench",
        "instance_id": "",
        "region": "",
        "profile": "",
    },
    "agent": {
        "max_steps": 8,
        "require_confirm": True,
        "command_timeout": 120,
        "history_size": 12,
    },
    "safety": {
        "blocked_patterns": ["rm -rf /", "mkfs", "dd if=", "chmod -R 777 /"],
        "require_confirm_patterns": ["rm ", "mv ", "del ", "kill ", "reboot"],
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并字典，override 覆盖 base。"""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    def __init__(self, path: str | None = None):
        if path:
            self.path = Path(path)
        elif os.environ.get("AI_TERM_CONFIG"):
            self.path = Path(os.environ["AI_TERM_CONFIG"])
        elif getattr(sys, "frozen", False):
            self.path = Path(sys.executable).resolve().parent / "config.json"
        else:
            self.path = Path("config.json")
        self.data = self._load()

    def ensure_user_config(self) -> bool:
        """Create config.json beside a frozen executable and return whether it was created."""
        if self.path.exists():
            return False

        if getattr(sys, "frozen", False):
            template = self.path.with_name("config.example.json")
            if not template.exists():
                bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
                template = bundled / "config.example.json"
            if template.exists():
                self.path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
                self.data = self._load()
                return True
        return False

    def _load(self) -> dict:
        data = json.loads(json.dumps(DEFAULTS))  # 深拷贝默认值
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            data = _deep_merge(data, user_cfg)
        # 环境变量优先级最高
        if os.environ.get("DEEPSEEK_API_KEY"):
            data["llm"]["api_key"] = os.environ["DEEPSEEK_API_KEY"]
        if os.environ.get("AI_TERM_SSH_HOST"):
            data["ssh"]["host"] = os.environ["AI_TERM_SSH_HOST"]
        if os.environ.get("WORKBENCH_INSTANCE_ID"):
            data["workbench"]["instance_id"] = os.environ["WORKBENCH_INSTANCE_ID"]
        if os.environ.get("WORKBENCH_BINARY"):
            data["workbench"]["binary"] = os.environ["WORKBENCH_BINARY"]
        return data

    @property
    def llm(self) -> dict:
        return self.data["llm"]

    @property
    def ssh(self) -> dict:
        return self.data["ssh"]

    @property
    def workbench(self) -> dict:
        return self.data["workbench"]

    @property
    def agent(self) -> dict:
        return self.data["agent"]

    @property
    def safety(self) -> dict:
        return self.data["safety"]

    def is_configured(self) -> bool:
        return bool(self.llm["api_key"]) and "替换" not in self.llm["api_key"]

    def validate(self) -> list[str]:
        """返回配置问题列表，空列表表示正常。"""
        issues = []
        if not self.is_configured():
            issues.append("DeepSeek API Key 未配置")
        return issues
