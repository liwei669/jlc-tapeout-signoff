# 证据目录

- [README 上手巡检](readme-walkthrough.md)
- [第二批真实板回归](more-boards.md)
- [真实板实测：铺铜直连与 CPL 位姿基准](real-board-pour-cpl.md)
- [成熟开源板误报复盘](mature-board-recall.md)
- [成熟开源板实测（第二轮）](mature-board-round2.md)
- [结论可信度复核](identity-and-evidence-scope.md)
- [铺铜进栅格 A/B 实测](region-model-ab.md)
- [与 EDA 侧交叉核对](eda-cross-check.md)
- [开源平台旗舰工程实测](oshwhub-flagship-board.md)：11 层 RK3588 板，三类导出缺口修复
- [实测反馈复核](feedback-20261209.md)：4 工程 23 板，四类误报根因与修法
- [25 板回归](feedback-20261209b.md)：6 个缺陷根因，v0.15.0 → v0.15.1
- [25 板回归标签](../regression/README.md)：脱敏期望集与跑法：能自动化的三步核对、7 Board 实测对照、做不到的部分：几何模型 vs 虚拟铺铜节点的逐板对比：证据范围、门控范围、重复位号身份、钻孔独立证据：多 Board 导出作用域 bug、7 块板修复前后对比：四类口径误报、角色语义与不可判结论的由来：外部工程脱敏实测、两处判定口径改进：6 块新板实测、8 层按层并行提速、确定性缺陷修复：照 README 逐条跑命令，核对退出码、耗时与产物（v0.4.0）

本目录放的是「跑过并留下痕迹」的证据，不是设计说明。所有文件都由仓库内命令生成，已脱敏（不含本机路径、用户名与凭据）。

## multivendor/ 多厂商模型接入记录

生成命令：

```powershell
python demo\multivendor_demo.py --provider deepseek --model deepseek-flash
python demo\multivendor_demo.py --provider doubao --model doubao-seed-2-1-lite-260915
```

记录内容是整段对话：模型名、它自己选中的工具、入参、工具返回摘要、它的结论。能证明的事：

1. 模型没有被指定工具名或参数格式，是在 MCP 工具清单里自己选的；
2. 同一套 `signoff_mcp.py` 与 `signoff/` 判定逻辑被两家厂商的模型直接调用，工具侧不感知厂商；
3. 换厂商只换 `demo/multivendor_demo.py` 里的一个适配器。

| 文件 | 厂商 | 模型 | 自决行为 |
| --- | --- | --- | --- |
| `deepseek-20261207-231908.md` | DeepSeek | deepseek-flash | 调 `signoff_check_package` 后又调 `signoff_explain_codes` 核对代码含义，并提醒 PASS 不等于电气设计正确 |
| `doubao-20261207-232105.md` | 豆包（火山方舟） | doubao-seed-2-1-lite-260915 | 选中 `signoff_check_package`，传 `with_artwork=true`，按 `counts` 汇报 0 问题 |

## mcp-client.txt 协议级调用记录

生成命令：`python demo\mcp_client_demo.py`

不依赖任何模型厂商：标准 MCP 客户端拉起 stdio 服务、列出工具、调一次真实签核。用于把「工具可被任意 MCP 宿主接入」与「某个厂商的模型能调它」这两件事分开证明。

## 复核方式

```powershell
python -m unittest discover -p "test_signoff*.py"
python -m signoff selftest
python -m signoff benchmark
```

`docs/benchmark.md` 是 `signoff benchmark` 的输出快照，`out/` 下的原始 json 与报告不入库（`.gitignore` 已排除）。
