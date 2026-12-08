# 投板签核目标验收表

核对日期：2026-12-08。环境：Windows、Python 3.15（本机验证；仓库要求 3.10 以上，虚拟环境用 `.venv`），嘉立创 EDA 专业版本机客户端。样本：三块 2 层真实工程的导出包，以及十块多层样例工程（4/6/8 层，结论见 `docs/evidence/multilayer-boards.md`）——CH224K 诱骗模块（已冻结为 `signoff/fixtures/ch224k`）、降压电源板（MP4573/MP20051）、多层控制板，后两者的包在 `out/signoff/` 下。

判定口径：“已达成”要求有可复现证据，命令与结果都写在本文里；“部分”表示主链路已跑通但结论未核验；“未达成”就是还没做，不写成“进行中”。

| 目标 | 判定标准 | 当前实测 | 结论 |
| --- | --- | --- | --- |
| 真实 EDA 工程一键导出制造包，且原工程零改动 | 一条命令产出全部制造文件；导出前后原工程文件 SHA256 全部一致 | `python -m signoff collect "<工程.eprj3>"` 一次产出 9 个制造文件加 `manifest.json`；三块真实板的 manifest `warnings` 均为空，结果中 `original_unchanged` 为真 | 已达成 |
| 三方网表等价可判定，且好板零误报 | S1 与 S2 的器件端点拓扑 0 差异，S2 与 IPC-356 在覆盖率 100% 下网表 0 差异；好板 verdict 为 PASS，error 与 warning 均为 0 | S1/S2 端点拓扑 0 条差异，S2/IPC-356 覆盖率 100%（51/51）、对账 0 条差异；CH224K `结论：PASS  无问题`，0 error、0 blocker、0 warn | 已达成 |
| 从制造文件反推物理连通性，检出开路与短路 | 桥连、钻孔偏移、漏孔等注入缺陷全部命中 | `short_bridge` 4/4、`drill_shift` 4/4、`drill_delete` 1/1、`pad_missing` 4/4；注入桥连后报告 `结论：FAIL   blocker=1`，单条 `[blocker] ARTWORK_SHORT U2.4 ... DM + DP` | 已达成 |
| 缺陷注入召回不低于 90% | 命中变异体数除以变异体总数 | 40 个真实变异体命中 40 个，召回 100%；15 种类型分类型召回均为 100%；干净板误报 0 条 | 已达成 |
| 小面积单板检查小于 2 秒 | 单次 `check` 墙钟时间含 artwork 反推与全部产物；大面积板按面积线性增长并如实记耗时 | 2 层小面积板完整 CLI 1.45s 到 1.85s；4 层板实测 1.9s（小）、9.8s、10.1s（约 200mm 见方），见 `docs/evidence/multilayer-boards.md` | 已达成 |
| 至少 3 个可运行测试用例 | 可离线运行、不依赖本机 EDA、有真实样本 | 149 个 unittest 全绿（`test_signoff_*.py`，含 MCP 服务 9 个，覆盖解析、拓扑比对、栅格、流程、基准）；另有冻结真实样本，`selftest` 与 `benchmark` 离线可复现 | 已达成 |
| 不依赖私有化构建 | 只用嘉立创 EDA 公开扩展 API，不依赖 PCB_Dfm 等私有化构建或云端服务 | 导出只用 `pcb_ManufactureData`、`sch_ManufactureData`、`pcb_PrimitivePad`、`pcb_PrimitiveComponent`、`pcb_Layer.getStackup`、`sys_FileSystem`；`check`、`selftest`、`benchmark` 完全离线 | 已达成 |
| 多板泛化 | 第二块真实板同样完成导出并给出判定，并至少验证一次多层板 | 三块 2 层真实板 + 6 块 4 层样例板 + 2 块 6 层 + 2 块 8 层（共 10 块样例板全部完成导出与判定）均完成导出与判定；4 层板的通孔假设与结论见 `docs/evidence/multilayer-boards.md` | 已达成 |
| 多层板建模 | 内层铜参与连通性建模，盲埋孔假设显式声明 | H616 板 `stats.artwork.layers` 显示四层各自连通块；8 层板八层连通块 2249–3007；多层板统一报 `STACKUP_MULTILAYER_ASSUMPTION`（通孔假设） | 已达成 |
| 多厂商模型接入（加分项） | 至少两家厂商的模型能各自决定调用签核工具，并对同一制造包得到同一结论 | DeepSeek `deepseek-flash` 与豆包 `doubao-seed-2-1-lite-260915` 各有一条真实调用记录，均自选 `signoff_check_package` 并得到 PASS / 0 问题；记录入库 `docs/evidence/multivendor/`，另有不依赖厂商的协议级记录 `docs/evidence/mcp-client.txt` | 已达成 |
| 演示视频 | 录屏展示真实 I/O、异常处理与局限性，并带参赛话题 | 真实 I/O、异常处理与局限性都可用 `demo/` 脚本离线复现；视频由作者另行录制（录制资料不随仓库提供） | 未达成 |

结论分布：已达成 9 项（含多厂商加分项），部分 0 项，未达成 1 项（演示视频待录制）。

“多板泛化”达成的是“能导出、能判定、能自证失效”，不是“三块板全部通过”：只有 CH224K 是 0 问题；MP4573 的 artwork 结论被门控降级（当轮不对 artwork 下结论，需人工跟进）；多层控制板的 IPC-356 只覆盖 76.9% 的引脚，未覆盖部分不做对账。

## 证据与位置

| 证据 | 位置 | 说明 |
| --- | --- | --- |
| 真实导出清单 | `out/signoff/<项目>-<时间>/manifest.json` | 每个产物的路径、大小、SHA256，各导出步骤耗时，`warnings` |
| 好板签核报告 | `out/signoff/<项目>-<时间>/report/` | `report.json`、`report.md`、`index.html`、`board.png`：结论、规模统计、逐条 finding、输入哈希、证据图 |
| 第二、三块板的签核报告 | `out/signoff/降压电源板-…/report/`、`out/signoff/多层控制板-…/report/` | 同上；含 `stats.artwork_conflict_ratio`、`stats.ipc_coverage` 等门控依据 |
| 缺陷注入基准 | `out/benchmark/benchmark.json`、`benchmark.md` | 40 个变异体的期望代码、命中代码、耗时、召回 |
| 冻结真实样本 | `signoff/fixtures/ch224k/` | 仓库内可直接跑的制造包快照 |
| 自动化测试 | `test_signoff_*.py` | 149 个用例 |
| 全新克隆复现 | `docs/evidence/fresh-clone-check.md` | 独立临时目录新克隆 + 新 venv，测试/自检/基准/签核/批量/证据包全部跑通（89 文件、1.61 MB） |
| 多层板实测记录 | `docs/evidence/multilayer-boards.md` | 三块 4 层样例板的规模、结论、耗时与建模假设，含内层参与建模的证据 |
| 在线示例报告 | https://liwei669.github.io/jlc-tapeout-signoff/ | 注入桥连后的真实 FAIL 报告（静态页面），评委无需安装即可查看结论、定位图与输入哈希 |
| 离线证据包 | `out/<项目>/signoff-bundle-*.zip`（`check --bundle`） | 报告产物 + 定位图 + 一页签核单 + 制造包原件 + 带 SHA256 的 manifest |
| MCP 服务 | `signoff_mcp.py`、`test_signoff_mcp.py` | 服务名 `tapeout-signoff`，工具名与边界见 README 第 10 节（MCP 服务） |

## 复现命令

```bash
# 1) 离线复现好板结论（不需要 EDA）
python -m signoff selftest

# 2) 离线复现召回、误报与耗时
python -m signoff benchmark

# 3) 单元测试
python -m unittest discover -p "test_signoff*.py"

# 4) 对已导出的制造包复跑签核（不需要 EDA）
python -m signoff check "out/signoff/<项目>-<时间>/package"

# 5) 真实工程重新导出（需要本机安装嘉立创 EDA 专业版）
python -m signoff collect "<工程.eprj3 路径>" --out out/signoff
```

Windows 下把 `python` 换成 `.\.venv\Scripts\python.exe`。

## 未达成与部分项的后续动作

1. **演示视频（未达成）**：由作者按录制资料录制，覆盖真实导出、好板通过、注入层偏与桥连后的定位、基准召回输出、报告与证据图，并在简介加入 `#嘉立创EDA AI生态热身赛`。录制前需确认画面里没有真实设计机密与私人路径。
2. **门控板的后续跟进（不属于验收项，但需要写清）**：MP4573 的 artwork 结论被降级，若要确认该板真实连通性，需要把铺铜写法纳入建模（当前按“归属网络加虚拟节点”处理，仍不适配该板的异形铜），或在 EDA 内导出无铺铜的中间层单独核对。

## 口径说明

- 本表只记录已实测的数字。“待核”“未核验”一律保留原样，不用“基本可用”“预计通过”替代。
- 194ms 到 245ms 是核心签核（含 artwork 反推、不含出图）的耗时，变异体平均 199ms 到 241ms 是 40 次单点变异签核的平均值，完整 CLI 含全部产物后是 1.45s 到 1.7s；三者口径不同，不可互相替代。机器负载会影响绝对耗时，结论与召回在复跑中不变。
- 基准里的“命中”是按变异体声明的允许代码集合判定的，不是“报告里出现任何一条问题就算过”；口径写在 `docs/tapeout-signoff.md` 第 6 节。
- 三块板的结论不可简化成“全部通过”：PASS 表示 0 条 error/blocker/warn，PASS_WITH_WARNINGS 表示存在需要人工确认的提示，其中 `ARTWORK_MODEL_LOW_CONFIDENCE` 明确表示当轮不对 artwork 下结论。
- 签核结论是“制造文件与设计意图是否一致”的静态证据，不等于板厂实际工艺能力，也不替代官方 DRC/ERC 与人工评审。
