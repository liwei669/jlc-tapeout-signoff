# 接入其它宿主

`signoff_mcp.py` 是标准 stdio MCP 服务，任何支持 MCP 的宿主都能接。这里给出三份可直接改路径使用的配置，以及一个不依赖模型的命令行入口。

## 共用约定

| 项 | 值 |
| --- | --- |
| 服务名 | `tapeout-signoff` |
| 启动命令 | `<仓库>\.venv\Scripts\python.exe` |
| 启动参数 | `<仓库>\signoff_mcp.py --allowed-root <工程根> [--allowed-root ...] --out-root <输出目录>` |
| 读取边界 | 只允许 `--allowed-root` 内的真实路径；路径含符号链接或目录联接一律拒绝 |
| 写入边界 | 只允许 `--out-root` 内；唯一会写盘的工具是 `signoff_collect` |
| 环境变量替代 | `EDA_MCP_ALLOWED_ROOTS`（JSON 字符串数组）、`LCEDA_CLI`（EDA CLI 路径） |

四个工具：`signoff_check_package`（离线签核制造包）、`signoff_collect`（调用嘉立创EDA 导出）、`signoff_benchmark`（跑 36 个变异体基准）、`signoff_explain_codes`（查问题代码含义）。

## 三份现成配置

| 宿主 | 文件 | 放到哪 |
| --- | --- | --- |
| Claude Desktop | [`claude_desktop_config.json`](claude_desktop_config.json) | `%APPDATA%\Claude\claude_desktop_config.json` 的 `mcpServers` |
| Cursor | [`cursor_mcp.json`](cursor_mcp.json) | `%USERPROFILE%\.cursor\mcp.json`，或 Settings → MCP 里新增 |
| VS Code（MCP 扩展） | [`vscode_mcp.json`](vscode_mcp.json) | 工程里的 `.vscode/mcp.json` |

三份都用占位路径（`C:\path\to\repo`），改成本机仓库路径即可；Windows 的 JSON 里反斜杠要写成 `\\`。

## 不依赖模型的命令行入口

不想接宿主时，直接用 CLI；离线命令在装了本机 EDA 之前也能跑：

```powershell
python -m signoff selftest
python -m signoff check signoff/fixtures/ch224k
python -m signoff benchmark
```

## 协议级自检

接好宿主之前，先用仓库自带客户端确认服务能被拉起来：

```powershell
python demo\mcp_client_demo.py
```

它会拉起服务、列出 4 个工具、真实调一次 `signoff_check_package`，输出 `PASS` 与四个计数。协议级记录见 [`docs/evidence/mcp-client.txt`](../docs/evidence/mcp-client.txt)。

## 已验证的真实调用

| 厂商 / 宿主 | 记录 | 说明 |
| --- | --- | --- |
| DeepSeek `deepseek-flash` | [`docs/evidence/multivendor/deepseek-20261207-231908.md`](../docs/evidence/multivendor/deepseek-20261207-231908.md) | 模型自选工具，先签核再查代码含义 |
| 豆包 `doubao-seed-2-1-lite-260915` | [`docs/evidence/multivendor/doubao-20261207-232105.md`](../docs/evidence/multivendor/doubao-20261207-232105.md) | 模型自选工具与参数，按 counts 汇报 |
| 无模型（纯协议） | [`docs/evidence/mcp-client.txt`](../docs/evidence/mcp-client.txt) | 标准 MCP 客户端调用 |

换厂商或宿主只换配置与适配器，`signoff/` 的判定逻辑与 `signoff_mcp.py` 一行不改。
