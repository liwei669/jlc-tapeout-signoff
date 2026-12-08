# 变更记录

本项目按里程碑提交，版本号从 0.1.0 开始。每条都对应可复现命令，不写“优化了体验”这类无法验证的描述。

## v0.1.0（2026-12-07）

首个可用版本：从嘉立创EDA 专业版工程导出制造包，反推 artwork 连通性，做三源同构签核与贴片真值核验。

### 导出链路

- `signoff collect`：复制工程副本后导出，前后各做一次 SHA256 快照，原工程零改动。
- 产物：`gerber.zip`、`ipc356a.txt`、`pads.json`、`sch_netlist.asc`、`cpl.csv`、`bom.csv`、`stackup.json`、`components.json`，外加 `manifest.json`（路径、大小、SHA256、步骤耗时、告警）。
- 每个产物一次扩展 invoke；导出前 `openDocument(pcbUuid)` + `waitForDocumentReady`；落盘走 `sys_FileSystem.saveFileToFileSystem`。
- 收尾按 PID 差集结束本次拉起的无窗口 `lceda-pro` 进程，避免残留进程占住单实例锁导致下一次导出超时。

### 解析与判定

- Gerber RS-274X：G36 区域按轮廓包含关系区分独立实心与挖空，渲染按文件顺序并尊重 LPC/LPD 极性。
- Excellon、IPC-D-356A（单位自动识别）、PADS 与原生 JSON 网表、CPL/BOM/叠层解析。
- artwork 反推：0.05mm 栅格 + 游程并查集；铺铜建成“归属网络”虚拟节点；焊盘覆盖按最近闪光衡量。
- 三源同构：S1/S2 按引脚划分判等（改名不算差异），两极元件按边比较；S2/IPC-356 在覆盖 100% 时对账，不足 100% 只对交集负责并出 `IPC_COVERAGE_PARTIAL`。
- 贴片真值：CPL 与 PCB 器件位姿、BOM 与板上器件三方核对；旋转错判 error，坐标口径差判 warn。
- 置信度门控：artwork 与设计侧冲突 ≥3 个网络且占比 >5% 时整体降级为提示并出 `ARTWORK_MODEL_LOW_CONFIDENCE`，当轮不对 artwork 下结论。
- 多层板声明：铜层数超过 2 层时额外报 `STACKUP_MULTILAYER_UNSUPPORTED`（warn），明确结论只覆盖外层。

### 证据与基准

- 报告：`report.json` / `report.md` / `index.html` / `board.png`（顶层红、底层蓝、双层紫；有铜绿圈、缺铜灰叉、问题红环）。
- 问题定位图：每条 blocker/error 生成 3mm 窗口、4 倍放大的裁图（`crops/`），标十字与红圈，焊盘中心按同网络/异网络着色并标位号引脚与网络名，`index.html` 内嵌、`report.json` 记 `finding_crops`。
- 一页式签核单：`signoff.pdf`（A4）汇总结论、规模、板面图、问题清单、定位图与输入文件 SHA256，可直接打印归档；生成失败只记 warning，不影响 verdict。
- 离线证据包：`check --bundle` 生成 `signoff-bundle-*.zip`，含报告产物、定位图、签核单、制造包原件与带 SHA256 的 manifest，供离线评审与归档。
- 缺陷注入基准：36 个单点变异体、11 种类型，召回 36/36，干净板误报 0；快照见 `docs/benchmark.md`。
- 三块真实工程实测：CH224K PASS 0 条；降压电源板 PASS_WITH_WARNINGS（warn 75、info 2，门控触发）；多层控制板 PASS_WITH_WARNINGS（warn 4、info 1，IPC 覆盖 76.9%）。
- 性能：核心签核 194–245ms；完整 CLI 1.45–1.56s（含出图、定位图与一页 PDF 签核单）。

### 接口

- CLI：`collect` / `check` / `selftest` / `benchmark` / `batch`；退出码 0 / 2 / 3 / 1 分别对应通过、板子不合格、结论未知、工具自身出错；`check --strict` 把 warn 也算失败，供流水线做零告警门禁。
- 批量签核：`batch <目录>` 递归发现制造包，逐块出完整报告，并写 `batch-summary.md/json` 汇总表（失败板列前几条问题）。
- MCP：stdio 服务 `tapeout-signoff`，四个工具（`signoff_check_package`、`signoff_collect`、`signoff_benchmark`、`signoff_explain_codes`），读写边界限制在 `--allowed-root` 与 `--out-root` 内。
- 多厂商接入：DeepSeek 与豆包（火山方舟）模型各自决定调用工具，记录见 `docs/evidence/`。

### 文档与演示

- 中文 README、英文 README、使用手册、设计实现、目标验收表、5 分钟演示分镜、录屏提词卡、基准明细。
- 演示脚本：`demo/run_demo.ps1`（六步）、`prepare_recording.ps1`（录前预演）、`mutants_demo.py`、`abnormal_demo.py`、`mcp_client_demo.py`、`multivendor_demo.py`。
- CI：GitHub Actions 在 Windows / Ubuntu × Python 3.10 / 3.13 上跑 133 个用例、`selftest` 与 `benchmark`。

### 已知限制（v0.1.0）

- 只判铜层连通性，不做阻抗、线宽、间距等规则检查。
- 只支持 2 层铜；盲埋孔与多层板未建模。
- 旋转校验依赖 `components.json`，缺失时该组检查降级。
- 0.05mm 栅格可能漏掉比栅格更细的颈缩。
- 铺铜建模对异形铜不总是适用，命中门控时只给提示、不下结论。
- IPC-356 覆盖率不足时只对交集对账，未覆盖部分的开路只能由 artwork 侧证明。
- 真实工程只验证过三块；异常与回归测试依赖单块冻结样本。
