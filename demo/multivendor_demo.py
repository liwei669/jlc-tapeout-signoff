"""多厂商模型接入演示：让大模型通过 MCP 自己决定调用签核工具。

要证明的事情只有一条：签核工具与模型厂商解耦——工具是 MCP 服务，模型只负责"决定调哪个工具、
传什么参数、怎么解释结果"。换厂商只换一个适配器，工具侧一行不改。

支持的适配器（都用标准 HTTP，不引入各家 SDK）：
    --provider deepseek    DeepSeek 官方（OpenAI 兼容接口）
    --provider openai      OpenAI 官方 / 任意 OpenAI 兼容网关
    --provider doubao      火山方舟（豆包），OpenAI 兼容接口
    --provider kimi        月之暗面 Kimi，经火山方舟 OpenAI 兼容接口
    --provider glm         智谱 GLM，经火山方舟 OpenAI 兼容接口
    --provider qwen        通义千问，经火山方舟 OpenAI 兼容接口
    --provider anthropic   Anthropic Messages API（工具调用协议不同，单独适配）

用法（仓库根目录）：
    set OPENAI_API_KEY=...                 # 也可以写进 .env，再用 --env-file 指过去
    python demo/multivendor_demo.py --provider deepseek --model deepseek-chat
    python demo/multivendor_demo.py --provider doubao --model doubao-seed-2-1-pro-260915
    python demo/multivendor_demo.py --provider anthropic --model claude-sonnet-4-5

脚本会把整段对话（模型名、工具名、入参、工具返回摘要）写进 out/demo/multivendor/ 下，
作为"真实调用记录"的原始证据。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from urllib.error import HTTPError, URLError  # noqa: E402
from urllib.request import Request, urlopen  # noqa: E402

DEFAULT_MODELS = {
    "deepseek": "deepseek-chat",
    "openai": "gpt-4o-mini",
    "doubao": "doubao-seed-2-1-lite-260915",
    "kimi": "kimi-k3-1-pro-261024",
    "glm": "glm-5-4-261123",
    "qwen": "qwen3-32b-20250429",
    "anthropic": "claude-sonnet-4-5",
}

# 每家厂商的默认端点与凭据环境变量；命令行仍可用 .env 覆盖。
# doubao / kimi / glm / qwen 都能从火山方舟的 OpenAI 兼容端点调用，key 统一走 ARK_API_KEY。
_ARK = {
    "key_env": "ARK_API_KEY",
    "base_env": "ARK_BASE_URL",
    "base": "https://ark.cn-beijing.volces.com/api/v3",
}
PROVIDER_DEFAULTS = {
    "deepseek": {
        "key_env": "OPENAI_API_KEY",
        "base_env": "OPENAI_BASE_URL",
        "base": "https://api.deepseek.com/v1",
    },
    "openai": {
        "key_env": "OPENAI_API_KEY",
        "base_env": "OPENAI_BASE_URL",
        "base": "https://api.openai.com/v1",
    },
    "doubao": _ARK,
    "kimi": _ARK,
    "glm": _ARK,
    "qwen": _ARK,
}

SYSTEM_PROMPT = (
    "你是硬件工程师的助手。用户给出一块已经导出好的 PCB 制造包目录，"
    "你要自己决定调用哪个签核工具、传什么参数，再根据工具返回的结论向用户汇报。"
    "只允许依据工具返回的数据下结论，不要编造数字；如果工具返回 ok=false，如实说明原因。"
)


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def _display_path(value: str) -> str:
    """记录里只写仓库相对路径，避免把本机绝对路径写进要提交的证据文件。"""
    try:
        return Path(value).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        return value


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def post_json(url: str, payload: dict, headers: dict, timeout: float = 120.0) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}：{detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"模型接口不可达：{exc.reason}") from exc


# ---------------------------------------------------------------------------
# 适配器：OpenAI 兼容（DeepSeek / OpenAI / 自建网关）
# ---------------------------------------------------------------------------

class OpenAICompatAdapter:
    def __init__(self, provider: str, model: str) -> None:
        self.provider = provider
        self.model = model
        defaults = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai"])
        self.key = os.environ.get(defaults["key_env"], "")
        self.base = (os.environ.get(defaults["base_env"]) or defaults["base"]).rstrip("/")
        if not self.key:
            raise RuntimeError(f"缺少 {defaults['key_env']}（可写入 .env 后用 --env-file 指定）")

    def tools_payload(self, tools: list[dict]) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", "")[:1000],
                    "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0}
        if tools:
            payload["tools"] = self.tools_payload(tools)
            payload["tool_choice"] = "auto"
        return post_json(f"{self.base}/chat/completions", payload, {"Authorization": f"Bearer {self.key}"})

    @staticmethod
    def assistant_message(response: dict) -> dict:
        return response["choices"][0]["message"]

    @staticmethod
    def tool_calls(message: dict) -> list[dict]:
        out = []
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            out.append({"id": call.get("id") or f"call_{len(out)}", "name": fn.get("name") or "", "args": args})
        return out

    @staticmethod
    def tool_result_message(call_id: str, text: str) -> dict:
        return {"role": "tool", "tool_call_id": call_id, "content": text}


# ---------------------------------------------------------------------------
# 适配器：Anthropic Messages API
# ---------------------------------------------------------------------------

class AnthropicAdapter:
    def __init__(self, model: str) -> None:
        self.provider = "anthropic"
        self.model = model
        self.key = os.environ.get("ANTHROPIC_API_KEY", "")
        self.base = (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")
        if not self.key:
            raise RuntimeError("缺少 ANTHROPIC_API_KEY")

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 1500,
            "system": SYSTEM_PROMPT,
            "messages": messages,
        }
        if tools:
            payload["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", "")[:1000],
                    "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
                }
                for t in tools
            ]
        headers = {
            "x-api-key": self.key,
            "anthropic-version": os.environ.get("ANTHROPIC_VERSION", "2023-06-01"),
        }
        return post_json(f"{self.base}/v1/messages", payload, headers)

    @staticmethod
    def assistant_message(response: dict) -> dict:
        return {"role": "assistant", "content": response.get("content") or []}

    @staticmethod
    def tool_calls(message: dict) -> list[dict]:
        return [
            {"id": block.get("id") or f"call_{i}", "name": block.get("name") or "", "args": block.get("input") or {}}
            for i, block in enumerate(message.get("content") or [])
            if block.get("type") == "tool_use"
        ]

    @staticmethod
    def tool_result_message(call_id: str, text: str) -> dict:
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": text}]}


def make_adapter(provider: str, model: str):
    if provider == "anthropic":
        return AnthropicAdapter(model)
    return OpenAICompatAdapter(provider, model)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

async def run_agent(provider: str, model: str, package: str, out_dir: str) -> int:
    adapter = make_adapter(provider, model)
    transcript: list[str] = []
    started = time.strftime("%Y-%m-%d %H:%M:%S")

    def record(line: str = "") -> None:
        print(line)
        transcript.append(line)

    record(f"# 多厂商接入实测记录")
    record()
    record(f"- 时间：{started}")
    record(f"- 厂商/适配器：{provider}")
    record(f"- 模型：{model}")
    record(f"- 工具通道：MCP over stdio（服务名 tapeout-signoff）")
    record(f"- 制造包：{_display_path(package)}")
    record()

    server = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "signoff_mcp.py"), "--allowed-root", str(ROOT), "--out-root", out_dir],
        cwd=str(ROOT),
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools_result = await session.list_tools()
            tools = [
                {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": getattr(t, "input_schema", None) or {},
                }
                for t in tools_result.tools
            ]
            record(f"MCP 服务：{getattr(getattr(init, 'server_info', None), 'name', 'tapeout-signoff')}"
                   f"，暴露 {len(tools)} 个工具：{', '.join(t['name'] for t in tools)}")
            record()

            user_prompt = (
                f"制造包在仓库内的 {_display_path(package)}（相对服务授权的仓库根目录）。"
                f"请调用签核工具检查这一包上板文件，"
                f"然后用一句话给出结论和问题数量；如果有 blocker/error，指出前两条。"
            )
            if provider == "anthropic":
                messages: list[dict] = [{"role": "user", "content": user_prompt}]
            else:
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ]
            record(f"## 第一轮：用户提问")
            record()
            record(f"> {user_prompt}")
            record()

            for turn in range(1, 5):
                response = adapter.complete([m for m in messages if m.get("role") != "system"], tools)
                message = adapter.assistant_message(response)
                calls = adapter.tool_calls(message)
                if not calls:
                    text = message.get("content")
                    if isinstance(text, list):
                        text = "\n".join(b.get("text", "") for b in text if isinstance(b, dict))
                    record(f"## 第 {turn} 轮：模型直接给出回答（未调用工具）")
                    record()
                    record(str(text))
                    break
                record(f"## 第 {turn} 轮：模型决定调用工具")
                record()
                messages.append(message)
                for call in calls:
                    record(f"- 工具：`{call['name']}`")
                    record(f"- 入参：`{json.dumps(call['args'], ensure_ascii=False)}`")
                    result = await session.call_tool(call["name"], call["args"])
                    text = "\n".join(p.text for p in result.content if getattr(p, "type", "") == "text")
                    try:
                        payload = json.loads(text)
                        brief = {
                            "ok": payload.get("ok"),
                            "verdict": payload.get("verdict"),
                            "counts": payload.get("counts"),
                            "findings_total": payload.get("findings_total"),
                            "report_paths": sorted((payload.get("report_paths") or {}).keys()),
                        }
                        record(f"- 工具返回（摘要）：`{json.dumps(brief, ensure_ascii=False)}`")
                        if payload.get("findings"):
                            for item in payload["findings"][:3]:
                                record(f"  - {item.get('severity')} {item.get('code')} {item.get('message', '')[:90]}")
                    except json.JSONDecodeError:
                        record(f"- 工具返回（原文前 400 字）：{text[:400]}")
                    messages.append(adapter.tool_result_message(call["id"], text))
                    record()

    record("## 结论")
    record()
    record("同一套签核工具，通过 MCP 被不同厂商的模型直接调用；工具侧不感知模型厂商。")
    record("适配器差异只在 HTTP 请求格式上，工具实现与判定逻辑完全复用。")

    out_path = Path(out_dir) / f"{provider}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(transcript) + "\n", encoding="utf-8")
    print(f"\n记录已写入：{out_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="多厂商模型通过 MCP 调用投板签核工具")
    parser.add_argument("--provider", choices=["deepseek", "openai", "doubao", "kimi", "glm", "qwen", "anthropic"], default="deepseek")
    parser.add_argument("--model", default="")
    parser.add_argument("--package", default=str(ROOT / "signoff" / "fixtures" / "ch224k"))
    parser.add_argument("--out-dir", default=str(ROOT / "out" / "demo" / "multivendor"))
    parser.add_argument("--env-file", default="")
    args = parser.parse_args()

    env_file = Path(args.env_file) if args.env_file else ROOT / ".env"
    load_env(env_file)
    model = args.model or DEFAULT_MODELS[args.provider]
    return asyncio.run(run_agent(args.provider, model, args.package, args.out_dir))


if __name__ == "__main__":
    raise SystemExit(main())
