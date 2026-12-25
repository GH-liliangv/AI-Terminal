"""Workbench 后端：通过阿里云 Workbench CLI 免公网连接 Linux ECS。

对齐官方文档的核心契约：
- 所有命令附带 --output json，结构化输出供 Agent 解析；
- exec 透传远程命令退出码；
- 失败时输出 {code, message} 结构化错误；
- 认证失败、实例不存在、云助手未运行等不可重试错误 immediate 上报，
  避免 Agent 循环重试导致会话爆炸。
"""

import json
import shutil
import subprocess

from .executor import CONSOLE_ENCODING, ExecResult

# 官方文档明确列出的不可重试错误：遇到即上报，不做自动重试
NON_RETRYABLE = (
    "InvalidAccessKeyId.NotFound",
    "IncompleteSignature",
    "InvalidParameter.InstanceId",
    "NoPermission",
    "profile not found",
    "CloudAssistantNotRunning",
    "InstanceNotRunning",
    "command not found",
)

INSTALL_HINT = (
    "未找到 workbench 命令。安装方式："
    "Windows PowerShell: irm https://workbench-cli.oss-cn-hangzhou.aliyuncs.com/install.ps1 | iex；"
    "Linux/macOS: curl -fsSL https://workbench-cli.oss-cn-hangzhou.aliyuncs.com/install.sh | bash。"
    "安装后执行 workbench config 配置最小权限 RAM 用户凭证，并重启终端使 PATH 生效。"
)


def is_non_retryable(message: str) -> bool:
    """判断错误是否为不可重试类型。"""
    text = (message or "").lower()
    return any(token.lower() in text for token in NON_RETRYABLE)


class WorkbenchExecutor:
    """调用本机 workbench 二进制，提供 exec/list/upload/download/session/version。"""

    def __init__(self, wb_cfg: dict, timeout: int = 120):
        self.binary = wb_cfg.get("binary") or "workbench"
        self.instance_id = wb_cfg.get("instance_id", "")
        self.region = wb_cfg.get("region", "")
        self.profile = wb_cfg.get("profile", "")
        self.timeout = timeout

    def check(self) -> tuple[bool, str]:
        """检查二进制与实例 ID 是否就绪，返回 (是否可用, 说明)。"""
        if not shutil.which(self.binary):
            return False, INSTALL_HINT
        if not self.instance_id:
            return False, (
                "未配置 workbench.instance_id（i-xxx 格式），"
                "请在 config.json 填写或设置环境变量 WORKBENCH_INSTANCE_ID。"
            )
        return True, ""

    def _args(self, subargs: list[str], json_output: bool = True) -> list[str]:
        args = [self.binary] + list(subargs)
        if self.region:
            args += ["--region", self.region]
        if self.profile:
            args += ["--profile", self.profile]
        if json_output:
            args += ["--output", "json"]
        return args

    def _invoke(self, subargs: list[str], json_output: bool = True) -> tuple[int, str, str]:
        """调用 workbench，返回 (进程退出码, stdout, stderr)。"""
        args = self._args(subargs, json_output)
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding=CONSOLE_ENCODING,
                errors="replace",
                timeout=self.timeout,
            )
            return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return -1, "", f"Workbench 命令超时（>{self.timeout}s）"
        except FileNotFoundError:
            return -1, "", INSTALL_HINT
        except Exception as e:
            return -1, "", str(e)

    @staticmethod
    def _parse(code: int, out: str, err: str, command: str) -> ExecResult:
        """解析 JSON 输出；兼容 text 输出与非 JSON 提示。"""
        data = None
        text = (out or "").strip()
        if text.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None

        # 错误结构：{code, message}
        if isinstance(data, dict) and "code" in data and "message" in data and "output" not in data:
            return ExecResult(command, "", str(data.get("message", "")),
                              int(data.get("code", 1) or 1), "workbench")

        # 成功结构：{output, stderr, exit_code}
        if isinstance(data, dict) and "output" in data:
            return ExecResult(
                command,
                str(data.get("output", "")),
                str(data.get("stderr", "")),
                int(data.get("exit_code", code)),
                "workbench",
            )

        # text 输出（upload/download/version 等）
        return ExecResult(command, out or "", err or "", code, "workbench")

    def run(self, command: str) -> ExecResult:
        """在 ECS 上执行一条命令，透传退出码。"""
        ok, msg = self.check()
        if not ok:
            return ExecResult(command, "", msg, -1, "workbench")
        code, out, err = self._invoke(["exec", "-i", self.instance_id, "-c", command])
        return self._parse(code, out, err, command)

    def list_instances(self, status: str = "", region: str = "") -> ExecResult:
        """查询 ECS 实例列表（list 命令必须显式指定 region）。"""
        args = ["list", "ecs", "-r", region or self.region or "cn-hangzhou"]
        if status:
            args += ["--status", status]
        code, out, err = self._invoke(args)
        return self._parse(code, out, err, " ".join(args))

    def upload(self, local: str, remote: str) -> ExecResult:
        """上传本地文件到实例（经 OSS 中转）。"""
        ok, msg = self.check()
        if not ok:
            return ExecResult("upload", "", msg, -1, "workbench")
        code, out, err = self._invoke(
            ["upload", local, remote, "-i", self.instance_id], json_output=False
        )
        return ExecResult(f"upload {local} -> {remote}", out, err, code, "workbench")

    def download(self, remote: str, local: str) -> ExecResult:
        """从实例下载文件到本地（经 OSS 中转）。"""
        ok, msg = self.check()
        if not ok:
            return ExecResult("download", "", msg, -1, "workbench")
        code, out, err = self._invoke(
            ["download", remote, local, "-i", self.instance_id], json_output=False
        )
        return ExecResult(f"download {remote} -> {local}", out, err, code, "workbench")

    def session(self, action: str = "list", session_id: str = "") -> ExecResult:
        """查看或关闭会话。"""
        args = ["session", "close"] if action == "close" else ["session", "list"]
        if action == "close":
            args += [session_id] if session_id else ["--all"]
        code, out, err = self._invoke(args)
        return self._parse(code, out, err, " ".join(args))

    def version(self) -> ExecResult:
        """查看 workbench 版本（用于诊断 PATH 问题）。"""
        code, out, err = self._invoke(["version"], json_output=False)
        return ExecResult("workbench version", out, err, code, "workbench")
