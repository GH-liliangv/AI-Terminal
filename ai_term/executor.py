"""命令执行器：本地 subprocess 与 SSH 远程双模式。"""

import locale
import os
import platform
import shlex
import shutil
import subprocess
from pathlib import Path
from dataclasses import dataclass, asdict

from .safety import sanitize

IS_WINDOWS = platform.system() == "Windows"
# Windows 控制台输出为 GBK(cp936)，强制 utf-8 解码会乱码；按平台选编码
CONSOLE_ENCODING = locale.getpreferredencoding(False) if IS_WINDOWS else "utf-8"


@dataclass
class ExecResult:
    command: str
    output: str
    stderr: str
    exit_code: int
    mode: str
    timed_out: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["output"] = sanitize(d["output"])[:8000]
        d["stderr"] = sanitize(d["stderr"])[:4000]
        return d


class LocalExecutor:
    def __init__(self, timeout: int = 120, cwd: str | None = None):
        self.timeout = timeout
        self.cwd = cwd or os.getcwd()

    def run(self, command: str) -> ExecResult:
        # 拦截 cd：子进程切目录不影响父进程，需直接更新执行器自身 cwd
        stripped = command.strip()
        if stripped.lower().startswith("cd ") or stripped.lower() == "cd":
            return self._change_dir(stripped)
        if IS_WINDOWS and (stripped.lower().startswith("cp ") or stripped.lower().startswith("copy ")):
            return self._copy_file(stripped)

        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=self.cwd,
                capture_output=True,
                text=True,
                encoding=CONSOLE_ENCODING,
                errors="replace",
                timeout=self.timeout,
            )
            return ExecResult(command, proc.stdout, proc.stderr, proc.returncode, "local")
        except subprocess.TimeoutExpired:
            return ExecResult(command, "", f"命令超时（>{self.timeout}s）", -1, "local", True)
        except Exception as e:
            return ExecResult(command, "", str(e), -1, "local")

    def _copy_file(self, command: str) -> ExecResult:
        """Provide a small cp/copy compatibility layer for Windows users."""
        try:
            parts = shlex.split(command, posix=False)
        except ValueError:
            parts = command.split()
        if len(parts) < 3:
            return ExecResult(command, "", "用法: cp <源文件> <目标文件>", 1, "local")

        source = Path(parts[1]).expanduser()
        destination = Path(parts[2]).expanduser()
        if not source.is_absolute():
            source = Path(self.cwd) / source
        if not destination.is_absolute():
            destination = Path(self.cwd) / destination

        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(source, destination)
            return ExecResult(command, f"已复制: {source} -> {destination}", "", 0, "local")
        except Exception as e:
            return ExecResult(command, "", f"复制失败: {e}", 1, "local")

    def _change_dir(self, command: str) -> ExecResult:
        """处理 cd 命令，使目录切换在会话内持久生效。"""
        parts = command.split(None, 1)
        target = parts[1].strip().strip('"') if len(parts) > 1 else os.path.expanduser("~")
        try:
            new_path = os.path.abspath(os.path.join(self.cwd, target))
            if not os.path.isdir(new_path):
                return ExecResult(command, "", f"cd: 目录不存在: {target}", 1, "local")
            self.cwd = new_path
            os.chdir(new_path)  # 同步进程 cwd，供 _context() 读取
            return ExecResult(command, f"已切换到: {new_path}", "", 0, "local")
        except Exception as e:
            return ExecResult(command, "", f"cd 失败: {e}", -1, "local")


class SSHExecutor:
    """通过系统 ssh 命令执行远程命令（无需 paramiko，零依赖）。"""

    def __init__(self, ssh_cfg: dict, timeout: int = 120):
        self.cfg = ssh_cfg
        self.timeout = timeout
        self.host = ssh_cfg["host"]
        self.port = ssh_cfg.get("port", 22)
        self.user = ssh_cfg["user"]
        self.password = ssh_cfg.get("password", "")
        self.key_path = ssh_cfg.get("key_path", "")
        self.connect_timeout = ssh_cfg.get("connect_timeout", 15)
        if not self.host:
            raise ValueError("SSH 模式需要配置 host")

    def _base_ssh_args(self) -> list[str]:
        args = [
            "ssh",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ConnectTimeout={self.connect_timeout}",
            "-p", str(self.port),
        ]
        if self.key_path:
            key = os.path.expanduser(self.key_path)
            args += ["-i", key]
        args.append(f"{self.user}@{self.host}")
        return args

    def run(self, command: str) -> ExecResult:
        args = self._base_ssh_args() + [command]
        try:
            # 有密码且无密钥时，用 sshpass（若系统安装）；否则依赖密钥或已建立的会话
            if self.password and not self.key_path and shlex.quote:
                sshpass = "sshpass"
                if _which(sshpass):
                    args = [sshpass, "-p", self.password] + args
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding=CONSOLE_ENCODING,
                errors="replace",
                timeout=self.timeout,
                input=None,
            )
            return ExecResult(command, proc.stdout, proc.stderr, proc.returncode, "ssh")
        except subprocess.TimeoutExpired:
            return ExecResult(command, "", f"SSH 命令超时（>{self.timeout}s）", -1, "ssh", True)
        except FileNotFoundError:
            return ExecResult(command, "", "未找到 ssh 命令，请安装 OpenSSH 客户端", -1, "ssh")
        except Exception as e:
            return ExecResult(command, "", str(e), -1, "ssh")


def _which(name: str) -> str | None:
    from shutil import which
    return which(name)


def get_executor(mode: str, config):
    """工厂：根据模式返回执行器（local / ssh / workbench）。"""
    timeout = config.agent["command_timeout"]
    if mode == "ssh":
        return SSHExecutor(config.ssh, timeout)
    if mode == "workbench":
        # 延迟导入，避免 workbench.py 引用 ExecResult 时形成循环依赖
        from .workbench import WorkbenchExecutor
        return WorkbenchExecutor(config.workbench, timeout)
    return LocalExecutor(timeout)
