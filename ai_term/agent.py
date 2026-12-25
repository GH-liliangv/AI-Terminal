"""Agent 主循环：意图识别 → 任务拆解 → 执行 → 动态调整 → 汇总。

对标 Workbench AI Agent 模式的核心能力：
- 自动识别命令与自然语言
- 智能任务拆解
- 动态流程调整（根据执行结果反馈）
- 上下文感知
"""

import json
import platform
from dataclasses import dataclass, field

from . import router
from .executor import get_executor, ExecResult
from .llm import LLMClient
from .safety import Risk, assess, sanitize
from .workbench import is_non_retryable


@dataclass
class StepResult:
    command: str
    purpose: str
    result: ExecResult
    risk: str


@dataclass
class AgentResponse:
    understood: str
    steps: list[StepResult] = field(default_factory=list)
    final_answer: str = ""
    risk: str = "low"
    blocked: bool = False
    exit_code: int = 0  # 透传最后一个失败步骤的退出码，供进程退出与 Agent 判断


class Agent:
    def __init__(self, config, mode: str = "local", auto_yes: bool = False,
                 json_mode: bool = False):
        self.config = config
        self.mode = mode
        self.auto_yes = auto_yes
        self.json_mode = json_mode
        self.llm = LLMClient(config)
        self.executor = get_executor(mode, config)
        self.os_name = "windows" if platform.system() == "Windows" else "linux"

    def _log(self, msg: str):
        if not self.json_mode:
            print(msg, flush=True)

    def _context(self) -> str:
        """构建环境上下文供 LLM 参考。"""
        import os
        info = f"操作系统: {self.os_name}\n执行模式: {self.mode}\n"
        if self.mode == "local":
            info += f"当前目录: {os.getcwd()}\n"
        elif self.mode == "ssh":
            info += f"远程主机: {self.config.ssh['user']}@{self.config.ssh['host']}\n"
        else:
            info += f"阿里云 ECS 实例: {self.config.workbench.get('instance_id', '未配置')}\n"
            info += "远程为 Linux。注意：exec 每次独立执行，不继承目录与环境变量；"
            info += "需要连续操作时用 && 把命令写在一条 -c 里。\n"
        return info

    def _parse_plan(self, raw: str) -> dict:
        """从 LLM 输出中提取 JSON 计划。"""
        text = raw.strip()
        # 去除可能的 markdown 代码块
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]
            if text.endswith("```"):
                text = text.rsplit("```", 1)[0]
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # 兜底：截取第一个 { 到最后一个 }
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                try:
                    return json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    pass
        return {
            "understood": "（计划解析失败，原文如下）",
            "steps": [{"command": "", "purpose": raw[:500]}],
            "risk": "unknown",
            "note": "LLM 输出不是合法 JSON",
        }

    def _confirm(self, command: str, risk: str) -> bool:
        if self.auto_yes:
            return True
        if risk == Risk.BLOCK:
            return False
        label = "【高风险】" if risk == Risk.CONFIRM else ""
        self._log(f"   {label}是否执行? [y/N] ")
        try:
            answer = input().strip().lower()
        except EOFError:
            return False
        return answer in ("y", "yes")

    def run(self, user_input: str) -> AgentResponse:
        resp = AgentResponse(understood="")

        # 后端预检：workbench 未安装或未配置实例时立即给出指引，
        # 不让用户先回答确认、再吃到一条失败结果
        if self.mode == "workbench" and hasattr(self.executor, "check"):
            ok, msg = self.executor.check()
            if not ok:
                resp.understood = "后端不可用"
                resp.exit_code = 1
                resp.final_answer = msg
                self._log(msg)
                return resp

        # ---- 意图路由：命令 or 自然语言 ----
        intent = router.classify(user_input, self.os_name)
        if intent == "command":
            self._log(f"[路由] 识别为 Shell 命令，直接执行")
            risk = assess(user_input,
                          self.config.safety.get("blocked_patterns"),
                          self.config.safety.get("require_confirm_patterns"))
            if risk == Risk.BLOCK:
                resp.understood = "危险命令，已拦截"
                resp.risk = risk
                resp.blocked = True
                resp.exit_code = 1
                resp.final_answer = f"命令被安全策略拦截：{user_input}"
                self._log(f"[安全] 危险命令已拦截: {user_input}")
                return resp
            if not self._confirm(user_input, risk):
                resp.understood = "用户取消执行"
                resp.final_answer = "已取消。"
                return resp
            result = self.executor.run(user_input)
            resp.understood = "直接执行命令"
            resp.exit_code = result.exit_code
            resp.steps.append(StepResult(user_input, "用户直接输入", result, risk))
            resp.final_answer = self._format_result(result)
            self._log(resp.final_answer)
            return resp

        # ---- 自然语言：检查 LLM 配置 ----
        if not self.config.is_configured():
            resp.understood = "未配置 LLM"
            resp.exit_code = 1
            resp.final_answer = "请先配置 DeepSeek API Key（config.json 或环境变量 DEEPSEEK_API_KEY）。"
            self._log(resp.final_answer)
            return resp

        self._log("[路由] 识别为自然语言，调用 LLM 规划任务...")
        try:
            raw = self.llm.chat(user_input, self._context())
        except Exception as e:
            resp.exit_code = 1
            resp.final_answer = f"LLM 调用失败: {e}"
            self._log(resp.final_answer)
            return resp

        plan = self._parse_plan(raw)
        resp.understood = plan.get("understood", "")
        resp.risk = plan.get("risk", "low")
        self._log(f"[理解] {resp.understood}")
        self._log(f"[计划] 共 {len(plan.get('steps', []))} 步，风险等级: {resp.risk}")

        # ---- 逐步执行 ----
        step_results = []
        for i, step in enumerate(plan.get("steps", []), 1):
            command = step.get("command", "").strip()
            purpose = step.get("purpose", "")
            if not command:
                continue

            risk = assess(command,
                          self.config.safety.get("blocked_patterns"),
                          self.config.safety.get("require_confirm_patterns"))
            if risk == Risk.BLOCK:
                self._log(f"[安全] 步骤 {i} 危险命令已拦截: {command}")
                resp.blocked = True
                step_results.append(StepResult(
                    command, purpose,
                    ExecResult(command, "", "被安全策略拦截", -99, self.mode),
                    risk,
                ))
                break

            self._log(f"\n[步骤 {i}/{len(plan['steps'])}] {purpose}")
            self._log(f"   $ {command}")
            if not self._confirm(command, risk):
                step_results.append(StepResult(
                    command, purpose,
                    ExecResult(command, "", "用户取消", -98, self.mode),
                    risk,
                ))
                self._log("   已跳过")
                continue

            result = self.executor.run(command)
            step_results.append(StepResult(command, purpose, result, risk))
            self._log(self._format_result(result))

            # 动态反馈：把结果喂回 LLM 决定是否继续（对标动态流程调整）
            if result.exit_code != 0 and i < len(plan["steps"]):
                err_text = sanitize(result.stderr) + " " + sanitize(result.output)
                # 官方建议：认证失败、实例不存在等不可重试错误立即上报，
                # 否则 Agent 反复重试会创建大量会话、耗尽服务端资源
                if is_non_retryable(err_text):
                    resp.final_answer = f"不可重试错误，已停止后续步骤：{err_text[:500]}"
                    self._log(f"[停止] {resp.final_answer}")
                    break
                feedback = (
                    f"上一步命令 `{command}` 执行失败（退出码 {result.exit_code}）：\n"
                    f"{sanitize(result.stderr)[:1000]}\n"
                    "请判断是否需要调整后续步骤。若继续，仅输出剩余步骤的 JSON 计划。"
                )
                try:
                    adj_raw = self.llm.chat(feedback, self._context())
                    adj_plan = self._parse_plan(adj_raw)
                    remaining = adj_plan.get("steps", [])
                    if remaining:
                        plan["steps"] = plan["steps"][i:] + remaining
                        self._log(f"[调整] 根据执行结果，LLM 重新规划了后续步骤")
                except Exception:
                    pass

        resp.steps = step_results
        # 退出码透传：取最后一个失败步骤的退出码，全部成功则为 0
        failed = [s for s in step_results if s.result.exit_code != 0]
        resp.exit_code = failed[-1].result.exit_code if failed else (1 if resp.blocked else 0)

        # ---- 汇总回答 ----
        if not resp.final_answer:
            if plan.get("note"):
                resp.final_answer = plan["note"]
            elif step_results:
                resp.final_answer = self._summarize(step_results)
            else:
                resp.final_answer = "（无命令执行）"

        self.llm.trim_history(self.config.agent["history_size"])
        return resp

    def _format_result(self, r: ExecResult) -> str:
        out = sanitize(r.output).strip()
        err = sanitize(r.stderr).strip()
        status = "✓" if r.exit_code == 0 else f"✗ (exit {r.exit_code})"
        lines = [f"   结果: {status}"]
        if out:
            lines.append(out[:4000])
        if err:
            lines.append(f"[stderr] {err[:1500]}")
        return "\n".join(lines)

    def _summarize(self, steps: list[StepResult]) -> str:
        """基于执行结果生成汇总（本地轻量汇总，不额外调用 LLM）。"""
        ok = sum(1 for s in steps if s.result.exit_code == 0)
        total = len(steps)
        last = steps[-1]
        head = f"已完成 {ok}/{total} 步。"
        if last.result.output.strip():
            head += "\n最后一步输出:\n" + sanitize(last.result.output).strip()[:2000]
        return head

    def explain(self, command: str, output: str) -> str:
        """命令解释功能。"""
        if not self.config.is_configured():
            return "请先配置 DeepSeek API Key。"
        return self.llm.explain(command, output, self.os_name)
