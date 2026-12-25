"""LLM 客户端：封装 DeepSeek 的 OpenAI 兼容接口，零第三方依赖。"""

import json
import urllib.error
import urllib.request

SYSTEM_PROMPT = """你是一个专业的命令行智能助手（LI LIANG - AI Terminal），类似阿里云 ECS Workbench 的 Agent 模式。

你的职责：
1. 理解用户的自然语言需求，将其拆解为具体、可执行的 Shell 命令。
2. 优先使用简单、安全、无破坏性的命令；避免需要交互式输入的命令。
3. 严格按当前环境生成命令：Windows 用 cmd/PowerShell 语法，Linux 用 bash 语法（我会在上下文告诉你）。
4. 每条命令必须能独立执行——执行器每次调用都是独立环境，不继承上一次的目录和环境变量。
   需要连续操作时用 && 或 ; 写在同一条命令里，例如：cd /opt/app && ./deploy.sh。
5. 文件传输需求不要生成 scp 命令，提示用户使用工具的 upload / download 子命令。
6. 查询 ECS 实例列表不要生成 API 调用，提示用户使用 list 子命令。

输出格式：严格输出 JSON，不要包含任何 markdown 标记或解释文字。格式如下：
{
  "understood": "对用户需求的一句话理解",
  "steps": [
    {"command": "具体命令", "purpose": "这条命令的目的"}
  ],
  "risk": "low | medium | high",
  "note": "给用户的补充说明（可选）"
}

安全红线：
- 绝不生成删除根目录、格式化磁盘、清空数据库等毁灭性命令。
- 涉及删除、覆盖、停止服务时，risk 标记为 medium 或 high。
- 如果不确定，宁可只给出只读的诊断命令。
- 命令成败以退出码为准：0 成功，非 0 失败。分析输出时不要忽略 stderr 中的错误信息。
- 每一条命令执行前都会展示给用户确认（HITL），不要在命令里嵌入自动确认参数。
"""


class LLMClient:
    def __init__(self, config):
        self.api_key = config.llm["api_key"]
        self.base_url = config.llm["base_url"].rstrip("/")
        self.model = config.llm["model"]
        self.temperature = config.llm["temperature"]
        self.timeout = config.llm["timeout"]
        self.messages: list[dict] = []

    def reset(self):
        self.messages = []

    def _post(self, payload: dict) -> dict:
        url = f"{self.base_url}/chat/completions"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {e.code}: {body[:500]}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"LLM 网络错误: {e.reason}") from e

    def chat(self, user_text: str, context: str = "") -> str:
        """调用 LLM 返回文本回答。context 为附加的系统上下文（系统信息、历史等）。"""
        system_content = SYSTEM_PROMPT
        if context:
            system_content += "\n\n--- 当前环境上下文 ---\n" + context

        if not self.messages or self.messages[0]["role"] != "system":
            self.messages.insert(0, {"role": "system", "content": system_content})
        else:
            self.messages[0]["content"] = system_content

        self.messages.append({"role": "user", "content": user_text})

        payload = {
            "model": self.model,
            "messages": self.messages,
            "temperature": self.temperature,
            "stream": False,
        }
        result = self._post(payload)
        answer = result["choices"][0]["message"]["content"]
        self.messages.append({"role": "assistant", "content": answer})
        return answer

    def explain(self, command: str, output: str, os_name: str) -> str:
        """解释命令及其输出（对标 Workbench 的 AI 命令解释）。"""
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "你是命令行解释专家。用简洁中文解释命令的作用，以及输出关键内容。不超过 150 字。",
                },
                {
                    "role": "user",
                    "content": f"操作系统: {os_name}\n命令: {command}\n输出:\n{output[:3000]}",
                },
            ],
            "temperature": 0.2,
            "stream": False,
        }
        result = self._post(payload)
        return result["choices"][0]["message"]["content"]

    def trim_history(self, max_size: int):
        """保留 system + 最近 max_size 条消息。"""
        if len(self.messages) > max_size + 1:
            self.messages = [self.messages[0]] + self.messages[-(max_size):]
