# 变更记录

本项目按里程碑提交。每条都对应可复现命令，不写“优化了体验”这类无法验证的描述。

## 未发布（下一版）

### 多层板实测与性能
- 6 层 / 8 层实测：07_FPGA_6L 8.7s（FAIL error=2）、10_ZU15EG_8L 49.8s（PASS_WITH_WARNINGS，巨型短路降级），记录在 `docs/evidence/multilayer-boards.md`。
- 铺铜归属从逐点几何射线法改成按铺铜包围盒批量栅格判定；8 层板 291s → 50s，并保留重叠铺铜的语义。
- 导出回退：大工程等待 60s、必要时先打开 Board 再枚举 PCB；多 Board 工程写清单警告，不再直接 `NO_PCB_FOUND`。
- 新增 `RASTER_RES_COARSENED`：板面积超过像素上限时自动放粗栅格并在报告里声明。
- 修复同一引脚号多焊盘（拨码开关公共脚）按字典覆盖导致的坐标误报，改为按坐标就近配对。

- 4 层板实测：三块用户提供的样例工程完成导出与判定，结果与假设见 `docs/evidence/multilayer-boards.md`。
- 内层铜已参与连通性建模（`inner1..inner6`）；多层板显式报 `STACKUP_MULTILAYER_ASSUMPTION`（通孔假设，盲埋孔未建模）。
- 性能：焊盘闪光查询改为网格索引、铺铜点判定加包围盒缓存；215mm 级 4 层板 45s → 10s，CH224K 核心签核 194–245ms → 124–140ms，基准平均 124ms。
- 通孔焊盘覆盖率取外层最大值，修复内层无闪光导致的误报漏画。
- 门控新增「巨型短路」规则：单条短路牵连 ≥8 个网络时判为平面层建模失效，整体降级并说明原因。

## v0.2.0（2026-12-08）

在 v0.1.0 的判定能力之上，补齐“证据能不能带得走”和“多人多板怎么用”。

### 报告与证据

- 问题定位图：每条 blocker/error 生成 3mm 窗口、4 倍放大的裁图（`crops/`），画十字与红圈；铜按网络重着色（绿=同网络、品红=短路铜），焊盘点按同网络/异网络/未知着色，并标位号.引脚与网络名；`index.html` 内嵌展示、`report.json` 记 `finding_crops`。
- 一页式签核单：`signoff.pdf`（A4）汇总结论、规模、板面图、问题清单、定位图与输入文件 SHA256，可直接打印归档；生成失败只记 warning，不影响 verdict。
- 离线证据包：`check --bundle` 生成 `signoff-bundle-*.zip`，含报告产物、定位图、签核单、制造包原件与带 SHA256 的 `manifest.json`，收包方无需 EDA 即可评审，也可对 `package/` 原样重跑复核。

### 批量与门禁

- 批量签核：`batch <目录>` 递归发现制造包，逐块出完整报告，并写 `batch-summary.md/json` 汇总表（失败板列前几条问题）。
- 严格模式：`check --strict` / `batch --strict` 把 warn 也算失败（退出码 2），供流水线做零告警门禁。

### 判定安全性

- 多层板显式声明：铜层数超过 2 层时额外报 `STACKUP_MULTILAYER_ASSUMPTION`（warn），结论只覆盖外层，不再给出“看起来完整”的 PASS。
- 导出可重复性：收尾按 PID 差集结束本次拉起的无窗口 `lceda-pro` 进程，避免残留进程占住单实例锁导致下一次导出超时；超时错误直接给残留进程数与关闭命令。

### 集成与演示

- `integrations/`：Claude Desktop / Cursor / VS Code 三份 MCP 宿主配置与接入说明。
- 多厂商接入记录：DeepSeek `deepseek-flash` 与豆包 `doubao-seed-2-1-lite-260915` 各一条模型自决调用记录，见 `docs/evidence/`。
- 演示材料：使用手册（中文 `docs/usage.md` 与英文 `docs/usage.en.md`，30 分钟从装环境到读报告）、5 分钟演示分镜、录屏提词卡、录前预演脚本 `demo/prepare_recording.ps1`、提交页文案。
- 文档图：板面证据图、定位图、HTML 报告截图、一页签核单实图，全部由真实产物渲染。

### 工程

- 评审期记录：`docs/results.md` 给复跑记录模板与回归判定口径。
- 在线示例报告：GitHub Pages 发布注入桥连后的真实 FAIL 报告（生成脚本 `tools/build_pages.py`）（<https://liwei669.github.io/jlc-tapeout-signoff/>），评委无需安装即可查看结论、定位图与输入哈希。

- CI：GitHub Actions 在 Windows / Ubuntu × Python 3.10 / 3.13 上跑 141 个用例、`selftest` 与 `benchmark`；同一分支的新提交会取消旧任务（concurrency），开发期降噪与分支模型见 `docs/ci.md`。
- 公开仓库历史已脱敏重建：不含本机路径、密钥与真实工程名。

## v0.1.0（2026-12-07）

首个可用版本：从嘉立创EDA 专业版工程导出制造包，反推 artwork 连通性，做三源同构签核与贴片真值核验。

### 导出链路

- `signoff collect`：复制工程副本后导出，前后各做一次 SHA256 快照，原工程零改动。
- 产物：`gerber.zip`、`ipc356a.txt`、`pads.json`、`sch_netlist.asc`、`cpl.csv`、`bom.csv`、`stackup.json`、`components.json`，外加 `manifest.json`（路径、大小、SHA256、步骤耗时、告警）。
- 每个产物一次扩展 invoke；导出前 `openDocument(pcbUuid)` + `waitForDocumentReady`；落盘走 `sys_FileSystem.saveFileToFileSystem`。

### 解析与判定

- Gerber RS-274X：G36 区域按轮廓包含关系区分独立实心与挖空，渲染按文件顺序并尊重 LPC/LPD 极性。
- Excellon、IPC-D-356A（单位自动识别）、PADS 与原生 JSON 网表、CPL/BOM/叠层解析。
- artwork 反推：0.05mm 栅格 + 游程并查集；铺铜建成“归属网络”虚拟节点；焊盘覆盖按最近闪光衡量。
- 三源同构：S1/S2 按引脚划分判等（改名不算差异），两极元件按边比较；S2/IPC-356 在覆盖 100% 时对账，不足 100% 只对交集负责并出 `IPC_COVERAGE_PARTIAL`。
- 贴片真值：CPL 与 PCB 器件位姿、BOM 与板上器件三方核对；旋转错判 error，坐标口径差判 warn。
- 置信度门控：artwork 与设计侧冲突 ≥3 个网络且占比 >5% 时整体降级为提示并出 `ARTWORK_MODEL_LOW_CONFIDENCE`，当轮不对 artwork 下结论。

### 证据与基准

- 报告：`report.json` / `report.md` / `index.html` / `board.png`（顶层红、底层蓝、双层紫；有铜绿圈、缺铜灰叉、问题红环）。
- 缺陷注入基准：36 个单点变异体、11 种类型，召回 36/36，干净板误报 0；快照见 `docs/benchmark.md`。
- 三块真实工程实测：CH224K PASS 0 条；降压电源板 PASS_WITH_WARNINGS（warn 75、info 2，门控触发）；多层控制板 PASS_WITH_WARNINGS（warn 4、info 1，IPC 覆盖 76.9%）。
- 性能：核心签核 194–245ms。

### 接口

- CLI：`collect` / `check` / `selftest` / `benchmark`；退出码 0 / 2 / 3 / 1 分别对应通过、板子不合格、结论未知、工具自身出错。
- CLI 新增 `explain` 子命令：离线查问题代码的中文含义（单查或列全部，支持 JSON）；代码表抽到 `signoff/codes.py`，与 MCP 的 `signoff_explain_codes` 共用同一份数据，避免两处文案漂移。
- MCP：stdio 服务 `tapeout-signoff`，四个工具（`signoff_check_package`、`signoff_collect`、`signoff_benchmark`、`signoff_explain_codes`），读写边界限制在 `--allowed-root` 与 `--out-root` 内。
- 文档：中文 README、英文 README、设计实现、目标验收表。

### 已知限制（截至 v0.2.0）

- 只判铜层连通性，不做阻抗、线宽、间距等规则检查。
- 只建模顶层与底层铜；多层板会显式报 `STACKUP_MULTILAYER_ASSUMPTION`，内层未校验；盲埋孔未建模。
- 旋转校验依赖 `components.json`，缺失时该组检查降级。
- 0.05mm 栅格可能漏掉比栅格更细的颈缩。
- 铺铜建模对异形铜不总是适用，命中门控时只给提示、不下结论。
- IPC-356 覆盖率不足时只对交集对账，未覆盖部分的开路只能由 artwork 侧证明。
- 真实工程只验证过三块；异常与回归测试依赖单块冻结样本。
