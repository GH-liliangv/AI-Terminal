#!/usr/bin/env python3
"""LI LIANG - AI Terminal - 自然语言驱动的智能终端（对标阿里云 ECS Workbench CLI）。

用法:
  python main.py "查看磁盘使用情况"              # 自然语言任务
  python main.py "df -h"                        # Shell 命令直接执行
  python main.py                                # 交互模式（/new /clear /help /mode /json）
  python main.py exec "df -h" --mode workbench  # 显式子命令：远程执行
  python main.py list --mode workbench          # 查询 ECS 实例
  python main.py upload ./app.jar /opt/app/ --mode workbench
  python main.py download /var/log/app.log ./ --mode workbench
  python main.py session list --mode workbench
  python main.py version
  python main.py --output json "检查内存"        # 结构化输出（--json 同义）
"""

import argparse
import json
import os
import shlex
import sys
import getpass
from pathlib import Path

# 确保包可导入
sys.path.insert(0, str(Path(__file__).parent))

from ai_term.config import Config
from ai_term.agent import Agent
from ai_term.safety import sanitize

VERSION = "1.1.2"

BANNER = r"""
  ___  _    ___   ___ _____ ___  _   _  ___  ___
 / _ \| |  / _ \ / __|_   _| _ \| | | |/ _ \/ __|
| (_) | |_| (_) | (__  | | |   /| |_| | (_) \__ \
 \___/|____\___/ \___| |_| |_|_\\___/ \___/|___/
  LI LIANG - AI Terminal · 自然语言驱动的智能终端
"""

HELP_TEXT = """LI LIANG - AI Terminal — 命令一览

自然语言（默认）：
  python main.py "查看磁盘使用情况"
  python main.py "df -h"                   识别为命令，直接执行

子命令（对标 Workbench CLI）：
  exec "df -h"                在目标机器执行一条命令
  list [--status Running]     查询 ECS 实例（需 --mode workbench）
  upload <本地> <远程>         上传文件到实例（需 --mode workbench）
  download <远程> <本地>       从实例下载文件（需 --mode workbench）
  session [list|close]        查看/关闭会话（需 --mode workbench）
  explain "命令" "输出"        解释命令及输出
  version                     查看版本（含 workbench 版本）
  help                        显示本帮助

全局参数：
  --mode local|ssh|workbench  执行模式（默认 local）
  --json                      结构化 JSON 输出
  --output json               Workbench 兼容写法，等价于 --json
  --yes, -y                   跳过确认（危险命令仍拦截）
  --config <path>             指定配置文件
  --region <id>               临时指定地域（list 用）

交互模式斜杠命令：
  /new      清空对话上下文
  /clear    清屏
  /help     显示帮助
  /mode     查看或切换执行模式
  /json     切换 JSON 输出
  /exit     退出
"""

SUBCOMMANDS = {"exec", "list", "upload", "download", "session", "version", "help", "explain"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="LI LIANG - AI Terminal - 自然语言驱动的智能终端",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input", nargs="*", help="自然语言指令、Shell 命令或子命令")
    p.add_argument("--mode", choices=["local", "ssh", "workbench"], default="local",
                   help="执行模式：local 本机 / ssh 远程 / workbench 阿里云免公网（默认 local）")
    p.add_argument("--json", action="store_true", dest="json_mode",
                   help="结构化 JSON 输出，供程序/Agent 解析")
    p.add_argument("--output", "-o", nargs="?", const="json", default=None,
                   choices=["text", "json"], help="输出格式（Workbench 兼容），--output json 等价于 --json")
    p.add_argument("--yes", "-y", action="store_true",
                   help="跳过执行确认（危险命令仍会被拦截）")
    p.add_argument("--config", default=None, help="指定配置文件路径")
    p.add_argument("--region", default=None, help="临时指定地域（list 子命令用）")
    p.add_argument("--status", default=None, help="list 子命令：按实例状态过滤")
    return p


def _normalize_code(code: int) -> int:
    """负数退出码（超时/内部错误）归一化为 1，避免 shell 转成 127。"""
    return code if code >= 0 else 1


def _emit_json(payload: dict, code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


def _emit_error(message: str, code: int = 1, as_json: bool = False) -> int:
    """按 Workbench 契约输出错误：JSON 为 {code, message}。"""
    if as_json:
        return _emit_json({"code": code, "message": sanitize(message)}, code)
    print(f"[错误] {message}", file=sys.stderr)
    return code


def _emit_exec_result(result, as_json: bool) -> int:
    """输出 executor 结果，透传退出码。"""
    code = _normalize_code(result.exit_code)
    out = sanitize(result.output).strip()
    err = sanitize(result.stderr).strip()
    if as_json:
        if code != 0:
            return _emit_json({"code": code, "message": err or out or "执行失败"}, code)
        return _emit_json({"output": out, "stderr": err, "exit_code": 0}, 0)
    if out:
        print(out)
    if err:
        print(err, file=sys.stderr)
    return code


def _emit_response(resp, as_json: bool) -> int:
    """输出 Agent 响应，透传退出码；JSON 同时保留 Workbench 与 Agent 字段。"""
    code = _normalize_code(resp.exit_code)
    last = resp.steps[-1].result if resp.steps else None
    if as_json:
        payload = {
            "ok": not resp.blocked and code == 0,
            "exit_code": code,
            "understood": resp.understood,
            "risk": resp.risk,
            "blocked": resp.blocked,
            "steps": [s.result.to_dict() for s in resp.steps],
            "answer": resp.final_answer,
        }
        if not resp.blocked and code == 0:
            # 成功时补齐 Workbench 契约字段，便于 Agent 直接消费
            payload["output"] = sanitize(last.output).strip() if last else ""
            payload["stderr"] = sanitize(last.stderr).strip() if last else ""
        else:
            payload["code"] = code or 1
            payload["message"] = sanitize(resp.final_answer)
        return _emit_json(payload, code)
    print(f"\n[完成] {resp.final_answer.strip()}")
    return code


def handle_subcommand(cmd: str, rest: list[str], args, config, agent, as_json: bool) -> int:
    """分派显式子命令，返回进程退出码。"""
    ex = agent.executor

    if cmd == "help":
        print(HELP_TEXT)
        return 0

    if cmd == "version":
        if hasattr(ex, "version"):
            r = ex.version()
            if as_json:
                return _emit_json({"output": r.output.strip(), "stderr": r.stderr.strip(),
                                   "exit_code": r.exit_code}, r.exit_code)
            print(f"LI LIANG - AI Terminal {VERSION}")
            if r.output.strip():
                print(r.output.strip())
            if r.stderr.strip():
                print(r.stderr.strip(), file=sys.stderr)
            return r.exit_code
        print(f"LI LIANG - AI Terminal {VERSION}")
        return 0

    if cmd == "explain":
        if not rest:
            return _emit_error("用法: explain \"命令\" \"输出\"", 2, as_json)
        command = rest[0]
        output = rest[1] if len(rest) > 1 else ""
        print(agent.explain(command, output))
        return 0

    if cmd == "exec":
        if not rest:
            return _emit_error("用法: exec \"命令\"", 2, as_json)
        resp = agent.run(" ".join(rest))
        return _emit_response(resp, as_json)

    if cmd == "list":
        if not hasattr(ex, "list_instances"):
            return _emit_error("list 子命令需要 --mode workbench（并先执行 workbench config 配置凭证）", 2, as_json)
        r = ex.list_instances(status=args.status or "", region=args.region or "")
        return _emit_exec_result(r, as_json)

    if cmd == "upload":
        if len(rest) < 2:
            return _emit_error("用法: upload <本地路径> <远程路径>", 2, as_json)
        if not hasattr(ex, "upload"):
            return _emit_error("upload 子命令需要 --mode workbench（ssh 模式请直接用 scp）", 2, as_json)
        return _emit_exec_result(ex.upload(rest[0], rest[1]), as_json)

    if cmd == "download":
        if len(rest) < 2:
            return _emit_error("用法: download <远程路径> <本地路径>", 2, as_json)
        if not hasattr(ex, "download"):
            return _emit_error("download 子命令需要 --mode workbench（ssh 模式请直接用 scp）", 2, as_json)
        return _emit_exec_result(ex.download(rest[0], rest[1]), as_json)

    if cmd == "session":
        if not hasattr(ex, "session"):
            return _emit_error("session 子命令需要 --mode workbench", 2, as_json)
        action = rest[0] if rest else "list"
        sid = rest[1] if len(rest) > 1 else ""
        return _emit_exec_result(ex.session(action, sid), as_json)

    return _emit_error(f"未知子命令: {cmd}", 2, as_json)


def _first_run_setup(config: Config) -> bool:
    """Interactively choose whether to enable AI text processing."""
    print("\n" + "=" * 72)
    print("AI-Terminal 首次启动")
    print("=" * 72)

    try:
        answer = input("是否启用自然语言处理（需要 API 地址和 API Key）? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"

    config.data["llm"]["enabled"] = answer in ("y", "yes", "是")

    if config.data["llm"]["enabled"]:
        try:
            base_url = input("API 地址 [https://api.deepseek.com]: ").strip()
        except (EOFError, KeyboardInterrupt):
            base_url = ""
        if base_url:
            config.data["llm"]["base_url"] = base_url

        try:
            api_key = getpass.getpass("API Key（输入时不会显示）: ").strip()
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            api_key = ""

        if not api_key:
            print("[提示] 未输入 API Key；自然语言处理未启用。")
            config.data["llm"]["enabled"] = False
            config.data["llm"]["api_key"] = ""
        else:
            config.data["llm"]["api_key"] = api_key
            print("[完成] 自然语言处理已启用。")
    else:
        config.data["llm"]["api_key"] = ""
        print("[完成] 已跳过配置；可以直接执行 Shell 命令。")

    try:
        config.path.parent.mkdir(parents=True, exist_ok=True)
        config.path.write_text(json.dumps(config.data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[完成] 配置已保存到：{config.path.resolve()}")
    except OSError as e:
        print(f"[警告] 配置保存失败：{e}")
        print("可设置环境变量 DEEPSEEK_API_KEY 临时启用自然语言处理。")

    print("=" * 72 + "\n")
    return config.is_configured()


def interactive(args, config, agent, as_json: bool) -> int:
    """交互模式：支持 Workbench 风格的斜杠命令。"""
    print(BANNER)
    if not config.is_configured():
        print("[提示] 未配置 DeepSeek API Key，自然语言功能不可用。")
        print("       命令直执模式仍可用。")
        print(f"       配置文件：{config.path.resolve()}")
        if os.name == "nt":
            print("       PowerShell 配置命令：Copy-Item config.example.json config.json")
            print("       然后运行：notepad.exe config.json")
        else:
            print("       配置命令：cp config.example.json config.json")
            print("       然后编辑 config.json")
        print("       也可设置环境变量 DEEPSEEK_API_KEY。\n")
    current_mode = args.mode
    as_json = as_json
    print(f"模式: {current_mode} | 输入 /help 查看命令，/exit 退出\n")

    while True:
        try:
            user_input = input(f"li-liang-ai ({current_mode})> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            return 0

        low = user_input.lower()
        if low in ("exit", "quit", "q", "/exit"):
            print("再见。")
            return 0
        if low in ("/new", "plaintext", "clear-context"):
            agent.llm.reset()
            print("上下文已清空。")
            continue
        if low == "/clear":
            os.system("cls" if os.name == "nt" else "clear")
            continue
        if low == "/help":
            print(HELP_TEXT)
            continue
        if low == "/json":
            as_json = not as_json
            print(f"JSON 输出: {'开启' if as_json else '关闭'}")
            continue
        if low == "/mode":
            parts = user_input.split()
            if len(parts) < 2:
                print(f"当前模式: {current_mode}；可用: local / ssh / workbench")
                continue
            new_mode = parts[1].lower()
            if new_mode not in ("local", "ssh", "workbench"):
                print("无效模式，可用: local / ssh / workbench")
                continue
            try:
                agent = Agent(config, mode=new_mode, auto_yes=args.yes, json_mode=as_json)
                current_mode = new_mode
                print(f"已切换到: {new_mode}")
            except Exception as e:
                print(f"切换失败: {e}")
            continue
        if not user_input:
            continue

        # 用 shlex 解析，保留 explain "命令" "输出" 中的引号参数
        try:
            parts = shlex.split(user_input, posix=True)
        except ValueError:
            parts = user_input.split()
        if parts and parts[0].lower() in SUBCOMMANDS:
            code = handle_subcommand(parts[0].lower(), parts[1:], args, config, agent, as_json)
            if code:
                print(f"[退出码] {code}")
            print()
            continue

        resp = agent.run(user_input)
        _emit_response(resp, as_json)
        print()


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    # --output json 为 Workbench 兼容别名
    as_json = args.json_mode or args.output == "json"

    config = Config(args.config)
    needs_first_run_setup = (
        not args.input
        and not as_json
        and not config.path.exists()
        and args.input is not None
    )
    if needs_first_run_setup:
        _first_run_setup(config)

    agent = Agent(config, mode=args.mode, auto_yes=args.yes, json_mode=as_json)

    if args.input and args.input[0].lower() in SUBCOMMANDS:
        cmd = args.input[0].lower()
        return handle_subcommand(cmd, args.input[1:], args, config, agent, as_json)

    user_input = " ".join(args.input).strip()

    if not user_input:
        if as_json:
            return _emit_json({"code": 1, "message": "交互模式不支持 --json / --output json"}, 1)
        return interactive(args, config, agent, as_json)

    resp = agent.run(user_input)
    return _emit_response(resp, as_json)


if __name__ == "__main__":
    sys.exit(main())
