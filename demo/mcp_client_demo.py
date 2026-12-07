"""用标准 MCP 客户端调一次签核工具，证明"任何 AI 宿主都能调"。

这条演示刻意不依赖任何模型厂商：它走的是 MCP 协议本身（stdio + JSON-RPC），
宿主可以是 Claude Desktop、Cursor、本仓库文档里列的任意客户端，也可以是
我们自己的 agent —— 工具侧完全一样。

用法（仓库根目录）：
    python demo/mcp_client_demo.py
    python demo/mcp_client_demo.py --package <制造包目录>

它做的事：拉起 signoff_mcp.py（子进程，stdio）→ 列出工具 → 列工具清单与入参 →
调 signoff_check_package 跑一次真实签核 → 把返回摘要打印出来。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="用标准 MCP 客户端调用投板签核工具")
    parser.add_argument("--package", default=str(ROOT / "signoff" / "fixtures" / "ch224k"))
    parser.add_argument("--out-dir", default=str(ROOT / "out" / "demo" / "mcp"))
    args = parser.parse_args()

    server = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "signoff_mcp.py"), "--allowed-root", str(ROOT), "--out-root", args.out_dir],
        cwd=str(ROOT),
    )
    print("启动 MCP 服务：", " ".join([server.command, *server.args]))
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = getattr(init, "server_info", None) or getattr(init, "serverInfo")
            version = getattr(init, "protocol_version", None) or getattr(init, "protocolVersion", "?")
            print(f"协议版本：{version}  服务：{info.name} {info.version}")
            tools = await session.list_tools()
            print(f"可用工具：{len(tools.tools)} 个")
            for tool in tools.tools:
                schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {}) or {}
                params = ", ".join((schema.get("properties") or {}).keys())
                print(f"  - {tool.name}({params})  {tool.description or ''}")
            print("-" * 70)
            result = await session.call_tool(
                "signoff_check_package",
                {"package_path": args.package, "with_artwork": True, "out_dir": ""},
            )
            text = "\n".join(part.text for part in result.content if getattr(part, "type", "") == "text")
            try:
                payload = json.loads(text)
                summary = {
                    "ok": payload.get("ok"),
                    "verdict": payload.get("verdict"),
                    "counts": payload.get("counts"),
                    "project": payload.get("project") or payload.get("package_dir"),
                    "report_paths": sorted((payload.get("report_paths") or payload.get("artifacts") or {}).keys()),
                }
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            except json.JSONDecodeError:
                print(text[:1200])
    print("-" * 70)
    print("MCP 调用完成：工具侧与宿主/模型厂商解耦，换宿主不需要改这个服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))