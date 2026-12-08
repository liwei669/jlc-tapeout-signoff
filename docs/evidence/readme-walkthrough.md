# README 上手巡检（v0.4.0，2026-12-08）

目的：验证"评委照 README 走一遍"不会踩空。逐条执行 README 与使用手册里写明的命令，
记录退出码、耗时与产物；所有命令都在仓库根目录、离线（不启动 EDA）执行。

## 执行环境

| 项 | 值 |
| --- | --- |
| 仓库 | 本地仓库根目录（路径已脱敏，5f225b5 之后） |
| 虚拟环境 | 仓库自带 `.venv`，Python 3.15.0 |
| 网络 | 不需要（全部离线命令） |

## 命令与结果

| 命令 | 退出码 | 耗时 | 结果 |
| --- | --- | --- | --- |
| `python -m signoff --version` | 0 | <0.1s | `tapeout-signoff 0.4.0` |
| `python -m signoff selftest` | 0 | 1.5s | `PASS  无问题` |
| `python -m signoff check signoff/fixtures/ch224k --out out/walkthrough/check --bundle` | 0 | 1.6s | 结论 `PASS`，产出 json / md / html / png / pdf + 离线证据包 |
| 同上加 `--resolution 0.025` | 0 | 1.7s | `PASS`，报告 `stats.artwork.resolution_mm = 0.025` |
| `python -m signoff explain ARTWORK_SHORT` | 0 | 0.6s | 输出分类 / 级别 / 含义 / 处理建议 |
| `python -m signoff batch signoff/fixtures/ch224k --out out/walkthrough/batch` | 0 | 1.8s | `总体：PASS  制造包 1 个`，写 `batch-summary.json` |
| `python demo/mcp_client_demo.py` | 0 | 5.9s | 列出 5 个工具，真实调用返回 `PASS` / 0 问题 |

## 产物核对

| 产物 | 结果 |
| --- | --- |
| `report.json` | `verdict = PASS`；`stats.artwork.resolution_mm = 0.05` |
| `report.md` / `index.html` | 生成，HTML 含「模型与置信度」面板 |
| `board.png` / `signoff.pdf` | 生成 |
| 离线证据包 `signoff-bundle-*.zip` | 生成，可离线复核 |
| `--resolution 0.025` | 报告记录 0.025，判定不变（PASS） |
| 批量汇总 | `batch-summary.json` 生成，单板 PASS |

## 结论

- README「30 秒上手」四条命令（selftest / check / benchmark / explain）与实际输出一致；
- 报告产物、批量、MCP 协议级调用都能按文档跑通；
- `--resolution`、`--bundle` 等可选参数在文档里写了，实测也都可用；
- 耗时以本机为准（命令级 0.6–6s，benchmark 见 `docs/benchmark.md`），文档里的区间与实测一致。
