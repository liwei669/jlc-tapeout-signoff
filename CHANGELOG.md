# 变更记录

本项目按里程碑提交。每条都对应可复现命令，不写“优化了体验”这类无法验证的描述。

> 仓库边界：本仓库只包含工程与判定验证。录屏提词卡、演示分镜与提交页文案随交付文档单独提供，不提交到仓库。

- 大板按层并行栅格化：8 层板从 43.8s 降到 35.2s（1.24×），结果与串行完全一致；
  可用 `SIGNOFF_ARTWORK_WORKERS` 控制（0 关闭、N 指定进程数），小样本板始终串行。
- 修复确定性缺陷：铺铜归属网络的平票处理与 artwork findings 的遍历顺序改为稳定排序，
  同一制造包在不同 `PYTHONHASHSEED` 下结论与证据点一致；新增两项用例（共 152 个）。
- 第二批 6 块真实板回归（智能家居、对讲机、B01、DJS-08、divider-console、exhibit-dimmer）：
  2 块有条件通过、3 块 FAIL（证据明确）、1 块无铜几何明确报 `SIGNOFF_CRASH`；
  详见 `docs/evidence/more-boards.md`。

## v0.15.3（2026-12-09）

### 验收表与交付边界对齐

- README 中英两份的目标验收表**删除了「演示视频」一行**：录制与提交材料不随仓库，
  不在 README 里承诺或说明；
- `docs/acceptance.md` 同步删除该行与「未达成项」条目，结论分布改为
  「已达成 10 项、部分 0、未达成 0」；表内 `40 个变异体 / 15 种类型` 等旧数字更新为
  **43 个变异体 / 18 种类型**；
- `demo/mutants_demo.py` 的注释去掉录制相关字眼。

### 基准快照更新到 43 个变异体

`docs/benchmark.md` 重新生成：43 个变异体、命中 43、召回 100%，与 v0.15.1 新增的
三个变异体（区域绘制带孔焊盘 / 坐标整体缩放 / 无位号多 Board 包）一致。

同时修掉一处会把本机绝对路径写进文档的问题：基准报告里的样本路径改为仓库内相对路径
（`signoff/fixtures/ch224k`），不再泄漏本机目录。

### 回归

| 项 | 结果 |
| --- | --- |
| 单元测试 | **224** 全绿（本次无新增用例，纯文档/文字与展示路径修正） |
| 缺陷注入 | 43/43，`accepted=True` |
| 仓库自检 | 通过（链接、数字、版本、脱敏、关键文件） |
| 25 板回归标签 | 未改动，仍为 25/25 |

## v0.15.2（2026-12-09）

### 25 板回归集脱敏入库

把第二轮实测的 25 块真实板的**人工复核期望**做成脱敏回归集，随仓库发布：

- `tools/regression/board-labels-25.json`：只保留**内容寻址 ID**（对该板 `package/` 输入文件的 SHA-256）
  与期望结论；`note` 已去掉工程名、板名、位号，只保留"为什么是这个结论"的通用依据；
- `tools/regression/README.md`：说明为什么只放标签（第三方工程不进仓库/不进 fixtures/不进 Release）、
  怎么在本地挂载制造包跑回归、新增样本的要求；
- 期望分布：PASS 5 / PASS_WITH_WARNINGS 9 / INDETERMINATE 11 / FAIL 0，v0.15.1 实测 **25/25 符合**。

### 修正 1 条人工期望标签

某 8 板工程的灯板：初版期望 `PASS_WITH_WARNINGS`（"2.54 倍缩放折叠成一条 warn"）。
v0.15.1 定位到缩放是**工具侧 IPC-356 单位反推缺陷**（111 条过孔参与跨度计算），修复后
IPC/pads/Gerber/CPL 四源逐项一致、无残留告警，按四态语义应为 `PASS`。

- 标签改为 `PASS`，`note` 记录依据；原始人工期望文件保留在样本提供方处，不进仓库；
- 修正前后差 1 条，其余 24 条不变（详细计数见 `docs/evidence/feedback-20261209b.md`）。

### 回归

| 项 | 结果 |
| --- | --- |
| 单元测试 | 223 → **224** 全绿（新增标签 schema/脱敏用例） |
| 缺陷注入 | 43/43，`accepted=True` |
| 25 板回归 | 25/25 符合、0 流程异常（对脱敏标签） |
| 干净板 / selftest | `PASS` / 通过 |

## v0.15.1（2026-12-09）

### 用 25 块真实板回归，修 6 个可复现缺陷（P0-1…P2-6）

输入：好友回传的 `signoff-handoff-20261209`（25 份 v0.15.0 制造包 + 25 份报告 + 人工复核期望表）。
第三方工程只用于本地回归，**没有**进入仓库、fixtures 或 Release 附件；下面只发布脱敏统计。

基线（v0.15.0）：21/25 符合期望，4 块不符（2 块 FAIL 应通过、2 块 UNKNOWN 应 INDETERMINATE）。

#### P0-1 区域绘制焊盘判定失效（RA6E2 U1.2）

`ARTWORK_PAD_INCOMPLETE`（覆盖率 0%）+ `ARTWORK_PAD_POSITION`（1.281mm）两条 error 同源：

- `pads.json` 的 POLYGON 点列交给 `_to_float` 后 w/h=0；
- `sampling_pads()` 只用 IPC 表，丢掉 pads.json 的几何与孔径；
- IPC 记录缺 Y 尺寸，钻孔档位里没有 1.14mm 的孔，最近孔匹配距离 1.281mm > 0.25mm 容差；
- 区域绘制判据（带孔 or 短边≥1mm）两条都不成立，豁免没生效。

修法：POLYGON 按外接框算 w/h 并保留点列；Pad 记录 `hole_diameter`；
`sampling_pads()` 优先 pads.json 几何、IPC 退为兜底；孔径优先用焊盘自带值；
孔匹配容差按焊盘短边放宽；多边形覆盖率只统计落在多边形内的采样点。
另外：闪光覆盖率不足（含"邻座小闪光被误认"）时按栅格铜像素复核，够高即判区域绘制焊盘。
结果：U1.2 进入 `ARTWORK_PAD_REGION_DRAWN`（info），两条 error 同时消失。

#### P0-2 整体缩放被当成 37 处独立错误（RGY 灯板）

真根因是 **IPC-356 单位反推**：`detect_units()` 的坐标跨度把 111 条 317 过孔记录也算进去了，
把单位反推成 0.001mm，整板坐标缩小 2.54 倍 → 37 条 `PAD_COORD_MISMATCH` + 37 条 `ARTWORK_PAD_POSITION`。

修法：只用"与 pads.json 同 (位号, 引脚)"的焊盘算跨度反推单位（过孔没有参考焊盘，不得参与）。
同时补 **整体缩放折叠** 作为防线：`expected/actual` 比值高度一致（≥90% 在 ±1%）且样本 ≥5 时，
折叠为一条 `PAD_COORD_SCALE_MISMATCH`（warn），文案提示确认导出单位后重导。
结果：该板 74 条 error → 0；因根因已修，无残留告警（详见"期望标签修正"）。

#### P0-3 无带位号焊盘的多 Board 包崩溃（v0.15.0 回归）

两块机械板（固定底板 / K210 固定板）判 UNKNOWN，blocker `SIGNOFF_CRASH: 's1_board_subset'`：
`board_refs` 为空时不写 `stats["s1_board_subset"]`，但 `executed` 仍为 True，随后索引 KeyError。

修法：空位号时写空结构并短路；登记 `MULTI_BOARD_NO_REFDES_PADS`（unjudged + info）；
放行清单该行显示"不适用（本板无带位号焊盘）"。
结果：两块板回到 INDETERMINATE。

#### P1-4 CPL 零向量被误折叠成整板偏移

`CPL_POSE_ORIGIN_MISMATCH` 的 expected==actual（18 个器件），被归入 (0,0) 桶并替换为
`CPL_BOARD_OFFSET`（"整体相差 (0.0, 0.0) mm"）。修法：折叠前过滤零向量桶，保留原 info。

#### P1-5 多 Board 源侧口径自相矛盾

两种子情形分开成两个状态，全库一致（方案 A）：

- 本板 0 个带位号焊盘（机械板）→ `MULTI_BOARD_NO_REFDES_PADS` + 放行清单"不适用"；
- 本板有焊盘、但裁剪后 0 个网络完全落在本板 → 放行清单"不适用（本板 0 网络）"，不阻止 PASS；
- `MULTI_BOARD_PARTIAL` 文案按三种情形分别说明"按板裁剪 N/M / 本板 0 网络 / 本板无位号焊盘"。

结果：11 块板该行状态与综合结论不再矛盾（如 PCB2 仍 PASS，状态"不适用"）。

#### P2-6 manifest.json 版本写死

`signoff/collect.py` 硬编码 `version: "0.1.0"`。改为 `manifest_version()`（=运行版本），
`selftest` 增加断言 `manifest_version() == __version__`。

### 新代码可验证

- 新增 3 个变异体：区域绘制带孔焊盘（`region_pad`）、坐标整体缩放 ×2.54（`coordinate_scale`）、
  无位号多 Board 包（`multi_board_mechanical`）；基准 40 → **43 个变异体，命中 43**。
- `explain` 收录 `PAD_COORD_SCALE_MISMATCH`、`MULTI_BOARD_NO_REFDES_PADS`，并支持 `--code` 写法。

### 25 板回归（v0.15.0 → v0.15.1）

| 口径 | v0.15.0（基线） | v0.15.1 |
| --- | --- | --- |
| 结论分布 | PASS 4 / PWW 8 / INDET 9 / FAIL 2 / UNKNOWN 2 | PASS 5 / PWW 9 / INDET 11 / FAIL 0 / UNKNOWN 0 |
| 与人工期望一致 | 21/25 | **24/25（原始标签）/ 25/25（修正 1 条标签后）** |
| FAIL | 2 块（均为误报） | 0 |
| 流程崩溃 | 2 块 | 0 |

**期望标签修正 1 条**：RGY 灯板的人工期望是 `PASS_WITH_WARNINGS`（"折叠成一条 warn"），
但 v0.15.1 定位并修掉了根因（单位反推缺陷），该板 IPC/pads/Gerber/CPL 逐项一致、无残留告警，
按四态语义应为 `PASS`。已在证据文档记录修正理由与前后计数，原始标签文件保留不改。

### 回归

| 项 | 结果 |
| --- | --- |
| 单元测试 | 222 → **223** 全绿 |
| 缺陷注入 | 43/43，`accepted=True` |
| 干净板 | `PASS`，0 条 |
| `selftest` | PASS（含 manifest 版本断言） |
| 25 板回归 | 24/25 原始标签、25/25 修正标签；0 流程异常 |

## v0.15.0（2026-12-09）

### 按实测反馈（4 个工程 / 23 块 PCB）修正四类误报与两类范围问题

反馈来源：朋友用 v0.14.0 复核 23 块真实板，报告里 P0/P1/P2 三级问题清单。
本轮把 P0 三项全部修掉、P1 三项修掉、P2 两项落地，并逐条回归。

#### P0-1 带孔/多边形/区域绘制焊盘（RA6E2 U1.2、蓝牙 U2.2、小车 UT1.1-3、RGY 37 焊盘）

现象：中心是孔的焊盘被采成 0% 覆盖 -> `ARTWORK_PAD_NO_COPPER` / `ARTWORK_PAD_INCOMPLETE`；
没有独立闪光 -> 最近闪光偏移 1.281mm -> `ARTWORK_PAD_POSITION`。

修法：
- 采样点从"中心一点"改为"中心 + 焊盘内环 8 点"（带孔焊盘只有环上有铜）；
- 没有自己闪光的焊盘，用栅格里焊盘区域（扣除孔）的铜像素占比算覆盖率，
  铜占比 >=50% 且（带孔或短边 >=1mm）判为**区域绘制焊盘**：
  不再按缺铜/偏移报，改为一条 `ARTWORK_PAD_REGION_DRAWN` info 聚合提示；
- 位置检查跳过区域绘制焊盘（最近闪光可能是邻居的盘）。

#### P0-2 坐标锚点（RGY：37/37 焊盘 PAD_COORD_MISMATCH，而 IPC 与 pads.json 逐脚坐标相同）

新增折叠：同一器件内全部焊盘偏移一致 -> 一条 `PAD_COORD_ANCHOR_SHIFT`（warn）；
整板偏移一致且横跨多器件 -> 一条 `PAD_COORD_BOARD_OFFSET`（warn）；
逐条明细保留在 evidence 里。37 条 error 收敛为器件级提示。

#### P0-3 拼板/整板偏移（HelloWord：247 条 CPL_POSITION_MISMATCH，全部 341.399mm）

新增折叠：同一偏移向量覆盖 >=5 个器件且占多数 -> 一条 `CPL_BOARD_OFFSET`（warn），
并提示"确认 CPL 基准原点（单板/拼板）后重导"。247 条 warn 收敛为 1 条。

#### P1-1 模型门控全量降级

`ARTWORK_MODEL_LOW_CONFIDENCE` 触发时，除连通性外，**焊盘覆盖类结论**（INCOMPLETE/SMALL/
NO_COPPER/OFFSET）一并降为 info：它们都建立在同一套铺铜栅格上，模型失效时一起不可信。
例外：`ARTWORK_PAD_POSITION` 保留原级别——它比的是 Gerber 闪光坐标与 IPC 坐标，
不依赖铺铜模型，整层偏移正是靠它抓出来的（缺陷注入 0.2/0.5mm 层偏仍 100% 命中）。

#### P1-2 真实层偏不被门控吃掉

新增"闪光核验的整层偏移"检测：铜中心偏移与闪光偏移同向同幅且 >=0.4mm 时，
判为真实层偏/对位缺陷，跳过模型门控。用于区分"整层移动"与"走线拉偏重心"的测量假象
（后者在成熟板上普遍存在，0.2mm 量级不算层偏）。

#### P1-3 CURRENT_PCB_UNKNOWN 自动重试

- JS：打开文档后轮询 `getCurrentPcbInfo()` 最多 20 次（每 0.5s）；
- Python：`CURRENT_PCB_UNKNOWN` / `NO_PCB_FOUND` 且未指定板名时自动重试一次并记录 warning。

#### P1-4 多 Board 工程按板执行 S1↔S2（原来直接"未执行"）

- 把 S1 裁剪到本 PCB 的位号：完全落在本板的网络照常对账，跨板网络登记范围说明；
- 放行清单"源侧对账已执行"由"未执行"变为"通过（按板裁剪：35/38 个网络）"；
- 子集对账的差异统一降为 warn（S1 被裁剪过，不能拿裁剪后的端点集合判接错）。

#### P2 报告可读性

- 首屏新增 **本次覆盖范围**：artwork 分辨率/层数、门控状态、源侧覆盖、IPC 覆盖率；
- 判定明细前新增 **按根因聚合**：按代码给出条数、代表位号/网络、建议动作。

### 回归

| 项 | 结果 |
| --- | --- |
| 单元测试 | 217 -> **221** 全绿 |
| 缺陷注入 | 40/40，`accepted=True` |
| 干净板 | `PASS`，0 条 |
| 本地 13 块真实板 | 结论与前版一致：STM32 类 PASS/PASS_WITH_WARNINGS、多层样例 INDETERMINATE、Supercap 仍 FAIL（真实源侧不一致） |
| 11 层旗舰板 | `INDETERMINATE`，6 warn |

## v0.14.0（2026-12-09）

### 一、S1↔S2 拓扑差异：按"实际差异端点"判断是否为导出缺口

真实板常见两类导出差异，此前都会被判成"接错"：

- 引脚号导出成 `*` / 空（2 脚阻容、连接器）：S1 写 `R1.*`，S2 写 `R1.2`，同一焊盘无法逐脚对；
- 位号在两侧命名不同（已由原有 `unmapped_refdes` 规则处理）。

现在用"两侧引脚集合的**对称差**"判断：只有差异端点**全部落在引脚号缺失的位号**上时才降为 warn，
其余真实差异仍判 error。Supercap 样例的 `MOS-G`（S2 多出 `LED1.1`、S1 没有）属于真实源侧不一致，
**保持 error**，需人工确认。

### 二、CPL 位置校验跳过结构件

安装孔（`H2/H3`）的 0.127mm 偏差是封装原点差异，不是贴偏。结构件角色不再参与 CPL 位置/旋转/板面校验。

### 三、平面层建模：一次可复现的负结果（如实记录）

尝试"按层铜占比识别平面层并从连通性模型里排除"：

- 实测 8 层板的 6 个内层铜占比 **0.68 / 0.85 / 0.85 / 0.87 / 0.88 / 0.89**；
- 按阈值排除会把**真实信号层**一并删掉（该板内层同时有平面和布线），
  反而制造 230 条假开路 + 32 条假短路；
- 结论：**不启用**该路径（`plane_fraction` 默认 0），负片平面/挖空语义需要更完整的建模，
  列为下一阶段工作。旗舰板继续以 `INDETERMINATE`（铺铜模型不可信）呈现——这是当前诚实边界。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40，`accepted=True` |
| 单元测试 | 215 → **217** 全绿（新增引脚号缺失降级、结构件跳过） |
| 11 层旗舰板 | `INDETERMINATE`，6 warn |
| 7 块成熟开源板 | 结论不变 |
| Supercap 4 层样例 | `FAIL` 1 error（S2 多 `LED1.1`，真实源侧不一致，需人工确认） |

## v0.13.0（2026-12-09）

### 焊盘偏移告警收敛：156 → 0（重心测量假象）

旗舰板首轮修复后仍剩 162 条 warn，其中 156 条是 `ARTWORK_PAD_OFFSET`（0.15–0.3mm）。
复核确认这是**测量口径**问题：该检查用"采样铜块重心 vs 焊盘中心"，
而走线/铺铜/热焊盘辐条会把重心拉偏，不是焊盘真的移了。

- 实测该板 9509 个焊盘，9112 个偏移 ≤0.02mm（排除全局平移）；
  156 个报警的恰好都是有走线连进来的焊盘；
- Gerber **闪光坐标**才是焊盘位置的权威证据（`ARTWORK_PAD_POSITION` 0 条）。

规则改为：铜中心偏移只在**同层闪光坐标也确实偏了**时才报；按铜中心偏移最大的那一层取证据
（通孔焊盘顶层正常、底层偏了，不能因顶层合格就放过）。

| 板 | 修复前 | 修复后 |
| --- | --- | --- |
| 11 层旗舰板 | 162 warn | **6 warn** |
| 6 层样例 | 11 warn | 4 warn |
| 8 层样例 | 12 warn | 3 warn |
| 8 层样例（原 1 error） | **FAIL** | **INDETERMINATE（0 error）** |
| 7 块成熟开源板 | — | 结论不变 |

缺陷注入基准仍 40/40 `accepted=True`（层偏变异体照常命中，闪光坐标确实偏移），
去掉的是测量噪声，不是检测能力。

证据记录已补进 [oshwhub-flagship-board](docs/evidence/oshwhub-flagship-board.md)。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40，`accepted=True` |
| 单元测试 | **215** 全绿 |
| 11 层旗舰板 | `INDETERMINATE`，6 warn（0 error） |
| 7 块成熟开源板 | LCD `PASS` / 2 `PASS` / 3 `PASS_WITH_WARNINGS` / 核心板 `INDETERMINATE` |
| 4/6/8 层样例 | 1 块 `FAIL`（源侧拓扑）、其余 `INDETERMINATE`；其中 8 层板从 FAIL 修正为 INDETERMINATE |

## v0.12.0（2026-12-09）

### 从开源平台下载真实旗舰工程并实测

用官方扩展 API（`sys_FileManager.importProjectByProjectFile`）把 `.epro2` 归档导入本地离线工程，
逐块导出后签核。样本：**11 铜层 / 1010 网络 / 6054 焊盘**的 RK3588 旗舰开发板（已量产并在售）。
另一份下载工程经检查没有 PCB（现成模组 + 3D 打印外壳），返回 `NO_PCB_FOUND`，是正确结论。

### 10 个 error → 0：三类真实导出缺口

| 报错 | 根因 | 修复 |
| --- | --- | --- |
| `ARTWORK_PAD_OFFSET VIA3437` | 过孔测试点不是元件焊盘，铜环中心≠测试点坐标 | 采样专用点（`sampling_only` / `VIA*`）不参与焊盘覆盖/偏移/位置判定 |
| `S1_S2_PIN_EXTRA/MISSING` ×8 | 同一焊盘两种命名：IPC-356 `T1..T4` vs pads.json `SHIELD0/SHIELD1` | 同器件内按坐标（≤0.15mm）建引脚别名，对账前映射 |
| `S1_S2_TOPOLOGY_MISMATCH` | 同一网络两种大小写：`VCC_3V3_mipi1` vs `VCC_3V3_MIPI1` | 网络名比较大小写不敏感，比较前合并大小写变体 |

修复后该板：`INDETERMINATE`（源侧 0 error；11 层平面层建模不可信 → 不可判），
与"已量产在售"的事实一致。

### 其它

- `collect` 支持直接打开 `.epro2/.epro` 单文件归档（复制与哈希只针对该文件）；
- 新增用例 4 个（网络名大小写合并、引脚别名按坐标、已匹配不产生别名）；
- 证据记录：[oshwhub-flagship-board](docs/evidence/oshwhub-flagship-board.md)。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40，`accepted=True` |
| 单元测试 | 211 → **215** 全绿 |
| 7 块成熟开源板 | 结论不变（LCD PASS / 2 PASS / 3 PASS_WITH_WARNINGS / 核心板 INDETERMINATE） |
| 11 层旗舰板 | `INDETERMINATE`（修复前 FAIL 10 error） |

## v0.11.0（2026-12-09）

第三阶段剩下的三项一次做完，并补上"与 EDA 侧交叉核对"的记录。

### 一、孔的层跨度：能证明才判

- 钻孔文件名能说明跨度：`*Through*` = 通孔（按定义连通全部铜层，**可证明**）、
  带层对（如 `1-2` / `L1-L4`）= 盲埋孔（解析出 span，只连这几层）。
- `build_connectivity` 按每个钻孔文件的 span 决定并哪几层，不再一律"全通孔"。
- `HOLE_SPAN_UNKNOWN` 只在"文件名既不是通孔也没有层对"时登记；多层板不再无条件不可判。
- 实测：4/6/8 层样例的钻孔文件都是 `PTH_Through`，`hole_span_unknown_files` 为空，
  多层板不可判项里只剩铺铜门控（真实剩余边界）。

### 二、临界连接半分辨率复核

- 连通性出现 error 级开路/短路时，自动用 **0.025mm** 再建一次模型做对照：
  复现的保留原级别（真实缺陷），不复现的降为 warn 并注明"疑似栅格量化粘连"。
- 只在有连通性 error 时才跑；像素超预算时跳过并写入 `stats.fine_verify=skipped_pixel_budget`（不静默）。
- 实测：层偏 +0.5mm 变异体有 2 条连通性结论在细栅格下不复现（降级），
  桥接变异体 0 条降级（真短路复现）。

### 三、热焊盘 / 反焊盘语义

- 铺铜包围判定从"环上铜占多数"升级为三种规则：
  `solid`（≥18/24 实心直连）、`thermal`（≥2 段辐条且覆盖 ≥4/24 热焊盘）、
  其余视为**反焊盘隔离/真孤立**（不判连接）。
- 证据里记录 `rule` 与 `spokes`，人工复核能看出是哪种连接。

### 四、README 与交叉核对

- 按需求移除 README 的「与比赛要求对应」章节（中英两份）；
- 新增 [eda-cross-check](docs/evidence/eda-cross-check.md)：能自动化的三步核对、
  7 个真实 Board 的实测对照、**做不到的部分**（无法自动登录平台下载、EDA 图形化仿真无脚本接口、不跑 DRC）。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40，`accepted=True` |
| 单元测试 | 205 → **211** 全绿（孔跨度 3 / 铺铜环 3） |
| 7 块成熟开源板 | LCD `PASS`；2 块 `PASS`；3 块 `PASS_WITH_WARNINGS`；核心板 `INDETERMINATE` |
| 4/6/8 层样例 | `INDETERMINATE`（只剩铺铜门控；孔跨度已可证明） |

## v0.10.0（2026-12-09）

### 铺铜进入铜栅格（几何模型成为默认）

复核 D 指出：默认连通性对铺铜用"网络投票 + 虚拟节点"，不是独立的物理证明。
这一轮把铺铜真正画进铜栅格，并用 A/B 实测决定默认模型。

- `RasterConfig.include_regions`：铺铜区域按绘制顺序进栅格（顺序依赖 v0.9.0 的 sequence 修复）；
- **默认改为几何模型**，可用 `SIGNOFF_ARTWORK_REGIONS=0` 或 `--no-regions` 回退；
  报告 `stats.region_model` 记录本次模型，便于历史对比。

A/B 实测（同一制造包两种模型各跑一次）：

| 样本 | 规模 | 分裂（旧/新） | 混网节点（旧/新） |
| --- | --- | ---: | ---: |
| 2 层干净板 | 184 区域 | 0 / 0 | 0 / 0 |
| 4 层样例 0.05mm | 512 区域 | 0 / 0 | 2 / **1** |
| 4 层样例 0.025mm | 512 区域 | **2 / 0** | 0 / 0 |
| 6 层样例 | 1708 区域 | 3 / 3 | 1 / 1 |
| 8 层样例 | 3590 区域 | 1 / 1 | 2 / 2 |

- **没有新增分裂或混网**（即没有制造假开路/假短路）；
- 4 层样本在 0.025mm 下旧模型 2 个假分裂网络（靠铺铜连接）被几何模型消掉；
- 耗时基本不变（8 层 18.4s → 17.6s）。

11 块真实板逐块对比：9 块无变化、**2 块改善**（`PASS_WITH_WARNINGS` → `PASS`）、**0 块变差**。
缺陷注入基准两种模型都是 40/40、`accepted=True`。

新增 CLI：`--regions`（强制几何）/ `--no-regions`（回退旧模型）；`benchmark` 同样支持。
证据记录：[region-model-ab](docs/evidence/region-model-ab.md)。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40，`accepted=True`（几何模型与旧模型一致） |
| 单元测试 | 202 → **205** 全绿 |
| 7 块成熟开源板 | LCD `PASS`；2 块提升为 `PASS`；3 块 `PASS_WITH_WARNINGS`；核心板 `INDETERMINATE` |
| 4/6/8 层样例 | `INDETERMINATE`（孔跨度 + 建模门控）；2 块 4 层样例 `FAIL`（与修复前一致） |

## v0.9.0（2026-12-09）

继续第三、四阶段：绘制顺序保真 + 多 Board 一次导出全部。

### 第三阶段：图元重写必须保持绘制顺序

Gerber 里 LPD（实心）与 LPC（挖空）按**文件顺序**生效：先铺铜、后挖空才是隔离带；
反过来会把隔离带填实。`image.sequence` 记录这个顺序，但 `replace()` 创建新对象后
序列里仍是旧对象，栅格化的"按对象身份对齐"会把新对象当成新增补到末尾 → 顺序丢失。

- 新增 `models.replace_image_features()`：批量重写图元时同步维护 sequence。
- `package.shift_artwork()`（导出器原点 → 板坐标）与 `defects._shift_layer()`
  （层偏变异体）都改走它；后者同时补上了 Region.holes 的平移。
- 新增用例 3 个：顺序本身正确 / 平移后顺序与对象仍然对齐 / 反证"顺序打乱会翻转结果"。

这条修的是"假铜"的来源：顺序丢了，铺铜会盖住挖空，隔离带消失 → 假连通/假短路。

### 第四阶段：多 Board 工程一次导出全部

- 新增 `collect --all-boards`：一次调用逐块导出工程内全部 PCB，每块一个独立制造包与
  manifest，另写 `collect-all.json` 汇总（含失败项，单块失败不影响其余）。
- 实测两份真实工程：2 Board / 2 PCB 工程 → 2/2 导出，逐块签核
  LCD `PASS`、核心板 `INDETERMINATE`；5 Board 工程可同样一次导出。
- `collect_all()` 会去掉"本次只导出第一个"的旧提示，改写为范围说明。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40 命中，`accepted=True` |
| 单元测试 | 199 → **202** 全绿 |
| 7 块成熟开源板 | LCD `PASS`；5 块 STM32 `PASS_WITH_WARNINGS`；核心板 `INDETERMINATE` |
| 4/6 层样例 | `INDETERMINATE`；4 层样例 `FAIL`（源侧拓扑，与修复前一致） |

## v0.8.0（2026-12-09）

继续复核报告的第三、四阶段：平面层证据边界 + 报告首屏放行清单 + 检查预设。

### 第三阶段：铺铜与孔的层跨度

- **开路降级只看"被隔离的那一块"**：网络在纯铜模型里分裂时，只要被隔离的焊盘四周被
  同网络铺铜包围（直连/花焊盘），就判为建模边界（`ARTWORK_POUR_CONNECTED`，warn）。
  此前要求"整网所有焊盘都被铺铜包围"才降级，条件过严，会把"只有一两个焊盘经铺铜连接"
  的 GND/电源网络误判成开路。
- **铺铜归属过滤**：已知归属别的网络的铺铜不再算作"同网络铺铜包围"，避免假降级。
- **孔的层跨度登记为不可判**：铜层数 > 2 时，盲孔/埋孔/背钻未建模，跨层连接按
  「金属化孔连通所有铜层」的假设处理。新增 `HOLE_SPAN_UNKNOWN` 不可判项，
  4 层以上板不再把"没发现跨层问题"当成"跨层已确认"。两层板不受影响（全通孔假设成立）。

证据记录：`stats.artwork_downgraded_codes`、`ARTWORK_POUR_CONNECTED.evidence.rule`
（`all_pads_pour_surrounded` / `isolated_block_pour_surrounded`）可追溯是哪条规则命中。

### 第四阶段：报告首屏与检查预设

- **放行清单进报告首屏**：HTML/Markdown 顶部新增「放行清单（能不能投）」，7 行状态
  （无已证实缺陷、无不可判项、源侧对账已执行、物理连通性有结论、证据范围完整、
  warn 已分类、综合结论），状态四态：通过 / 需人工确认 / 未执行 / 不通过。
  不用读者自己去拼结论。
- **`--profile` 检查预设**：`auto`（默认）/ `quick`（只做源侧对账）/ `2l`（两层板，
  不登记孔跨度不可判）/ `multilayer`（多层板，跨层按全通孔假设）。写进
  `stats.profile`，便于回归集按板型比对。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40 命中，`accepted=True` |
| 单元测试 | 194 → **199** 全绿 |
| 7 块成熟开源板 | LCD `PASS`；5 块 STM32 `PASS_WITH_WARNINGS`；核心板 `INDETERMINATE`（孔跨度+铺铜门控） |
| 4/6/8 层样例 | `INDETERMINATE`（`HOLE_SPAN_UNKNOWN` + 建模门控） |

## v0.7.0（2026-12-09）

### 一、按"对功能的影响"校准严重程度（外部反馈驱动）

反馈很直接：5 块 STM32 板是**已制造、功能正常**的真实工程，却被判 `FAIL`——这不合理，
"有些错误对整个功能没有影响，那就算合格"。复核这些 FAIL 的构成后确认两件事：

1. 重复位号是**数据卫生问题**（不影响板厂制造与整板功能），却被定成 error；
2. GND/3.3V 的 artwork 开路只隔离了两脚无源器件（LED 阴极、滤波电容），
   或由未建模的铺铜引起——对整板功能没有影响。

处理原则改为：**严重程度按对制造与功能的影响定，不按"数据是否完美"定**。

| 影响 | 判定 | 例子 |
| --- | --- | --- |
| 影响制造/连通/装配 | `error`/`blocker` → `FAIL` | 桥接、漏孔、焊盘缺失、贴片转错 |
| 影响局部/指示/可选器件 | `warn` → `PASS_WITH_WARNINGS` | LED 阴极孤立、局部去耦开路 |
| 数据卫生（不影响功能） | `warn` | 位号重复、BOM 与位姿命名不一致 |
| 模型边界判不了 | 不可判 → `INDETERMINATE` | 平面层/铺铜建模失效 |

具体改动：

- `DUPLICATE_REFDES_IDENTITY`：error → **warn**；多 Board 工程里不再额外登记不可判
  （S1↔S2 本来就被 `MULTI_BOARD_PARTIAL` 声明跳过）。
- 新增 `ARTWORK_OPEN_LOW_IMPACT`（warn）：网络分裂但被隔离的只有两脚无源器件。
- 重复位号相关的 artwork 短路/开路结论**不再输出**（焊盘身份不唯一，配对不可靠），
  统计跳过条数写入 `stats.artwork_skipped_duplicate_identity`。
- 结果：5 块成熟板从 5 × `FAIL` 变为 5 × `PASS_WITH_WARNINGS`，与"已制造、功能正常"一致；
  缺陷注入基准仍是 40/40、`accepted=True`（检测能力没有下降）。

### 二、第三阶段：几何变换保持性

- `shift_artwork` 现在同时平移 **Region 的挖空多边形（holes）**。此前只移外轮廓，
  会让挖空留在原坐标，出现"平移前该处无铜、平移后该处有铜"的假铜。
- 新增用例：区域+挖空+画线平移后坐标与 `dark` 极性都保持不变。

### 三、第四阶段：打包与协议一致性

- **wheel 修复**：`packages` 只收了 `signoff`，顶层 MCP 入口 `signoff_mcp.py` 没进包，
  内置样本 `signoff/fixtures/**` 也没进 —— 装完 wheel 后 `selftest` 失败、MCP 服务缺失。
  现在 `py-modules = ["signoff_mcp"]`、`package-data` 增加 `fixtures/**/*`。
  隔离安装验证：`import signoff_mcp` 正常，`selftest` → `PASS 无问题`（57 个文件入包）。
- **`pyproject.toml` 描述乱码修复**（原文件是 GBK 被当 UTF-8 读）。
- **MCP 返回不可判**：`signoff_check_package` 响应新增 `unjudged` 列表，
  客户端可以区分"没判定"和"没问题"。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40 命中，`accepted=True`，结论分布 FAIL 33 / PASS_WITH_WARNINGS 6 / PASS 1 |
| 单元测试 | 191 → **194** 全绿 |
| 5 块成熟开源板 | 5 × `PASS_WITH_WARNINGS`（此前 5 × `FAIL`） |
| wheel 隔离安装 | `import signoff_mcp` 成功，`selftest` PASS |

## v0.6.0（2026-12-09）

外部只读复核（codex）在 v0.5.1 上发现四类"结论可信度"问题，这一版按"先让证据与验收本身可信"的顺序修完前两阶段。
结论语义没有放宽：该 FAIL 的仍然 FAIL，但"没检查"不再被当成"检查过没问题"。

### 一、证据范围：没检查 ≠ 没问题

- 缺网表/缺焊盘/缺 IPC-356，或 `--no-artwork` 跳过物理检查时，新增 `SIGNOFF_SCOPE_PARTIAL`（info）
  并把缺失项登记为**不可判**（`EVIDENCE_MISSING_S1/S2/IPC`、`ARTWORK_CHECK_SKIPPED`）。
  修复前：把核对源清空后仍返回 `PASS` 0 条；修复后：`INDETERMINATE`。
- 签核流程自身异常（缺必需文件等）结论改为 **`UNKNOWN`**（退出码 3），不再被 reading 成"板子有问题"。
- 批量签核找不到任何制造包 → `UNKNOWN`（退出码 3），不再返回 `PASS`。

### 二、门控只降级"连通性推导"的结论

- `ARTWORK_SHORT/OPEN/POUR_CONNECTED` 才受建模门控影响；焊盘位置、偏移、覆盖率是
  Gerber 闪光 vs IPC 坐标的独立几何证据，**保留原严重程度**。
- 影响：删孔/层偏类缺陷不再被门控"洗成" info；8 层样例板从"全降级"变为 1 条独立几何 error。
- `ARTWORK_PAD_POSITION` 阈值改为 0.1/0.3mm 分级（栅格量化 0.05mm，0.05mm 阈值低于量化误差）。

### 三、物理对象身份（真实开源板上的关键修复）

- 真实板上存在"一块板 12 个 C1、5 个 C2"：`(位号, 引脚号)` 不是唯一身份，按位号做集合运算会
  把不同器件压成一个 → 既误报"网络合并/分裂"，也漏掉重复实例的贴片错误。
- 新增 `DUPLICATE_REFDES_IDENTITY`（error）显式诊断，并把涉及这些位号的网表结论登记为不可判
  （不再输出假差异，统计跳过条数）。
- CPL 对重复位号改按坐标配对**物理实例**逐个检查旋转/板面/位置，实例数不一致报
  `CPL_INSTANCE_COUNT_MISMATCH`。实测：把真实板第一个 C1 旋转 90°，旧实现无反应，新实现命中。

### 四、钻孔 vs 焊盘的独立证据

- 新增 `DRILL_HOLE_MISSING`（error）与 `DRILL_HOLE_OFFSET`（warn/error）：金属化孔焊盘在钻孔文件里
  找不到对应孔、或孔心偏移，不依赖铜连通性建模，因此不受门控降级。
- 处理了槽孔（长圆孔由多个钻孔叠成）、PTH/PTH_Via 双文件重复孔、结构孔（安装孔多为非金属化）、
  退化尺寸焊盘（模块邮票孔）等口径，避免误报。

### 五、验收本身变严格

- 缺陷注入基准新增验收契约：`EXPECTED_KIND_COUNTS`（必须 40 个、15 类齐全）+
  `EXPECTED_MIN_SEVERITY`（逐类最低严重程度），输出 `accepted` 与 `acceptance_problems`；
  不再用"80% 召回"这种百分比门槛。当前 `accepted=True`。
- 明确 40/40 的含义：这是"期望代码全部命中"，不等于"40 个缺陷都以 FAIL 阻断"；
  基准同时输出结论分布（当前 FAIL 33 / PASS_WITH_WARNINGS 6 / PASS 1）。
- `tools/board_regression.py`：包身份改用内容哈希（`board-<sha256>`），标签必须覆盖且只覆盖发现的包、
  校验结论值、逐包精确比对期望结论、`--no-artwork` 与标签同用时拒绝运行。

### 回归

| 项 | 结果 |
| --- | --- |
| 干净板 | `PASS`，0 条 |
| 缺陷注入 | 40/40 命中，`accepted=True`（含逐类最低严重程度） |
| 单元测试 | 175 → **191** 全绿 |
| 7 块成熟开源板 | LCD `PASS`、核心板 `INDETERMINATE`、其余 5 块 `FAIL`（重复位号 + 真实 GND 开路） |
| 10 块多层样例 | 8 块 `INDETERMINATE`、1 块 `FAIL`（独立几何 error）、1 块 `FAIL`（源侧拓扑） |

## v0.5.1（2026-12-08）

用两块成熟开源板（7 Board / 7 PCB）复跑 v0.5.0，发现一个更底层的 bug，并把它和两类口径一起修掉。
结论从"7 块全部 FAIL"修到与人工复核逐板一致。

- **修复多 Board 工程的导出作用域**：`17_components.js` 原先写死 `pcbs[0]`，总是导出第一个 PCB，
  于是 A 板的器件位姿被拿去和 B 板的贴片文件对账，刷出成片假"漏料/多料/贴反"。
  现在改读当前打开的 PCB；`collect` 新增 `--board` / `--pcb` 逐块导出，输出目录带板名。
- **两脚对称件 180° 旋转不算缺陷**：新增 `CPL_ROTATION_SYMMETRIC`（info）。电阻/电容/电感/无极性
  二极管旋转 180° 电气等价，CPL 与位姿的 0/180 约定不一致是常见口径差；90° 仍判 error。
- **`MULTI_BOARD_PARTIAL` 降为 info**：能精确控制导出哪一块后，它是范围说明而不是缺陷。
- **缺陷基准同步**：180° 变异体改用多位脚或带极性器件，避免把口径差当缺陷测；召回保持 40/40。
- 新增脱敏实测记录 `docs/evidence/mature-board-round2.md`（7 块板修复前后对比）。
- 用例 175 全绿；内置干净板 `PASS`。

## v0.5.0（2026-12-08）

用两个嘉立创开源广场的成熟工程（7 个 Board / 7 个 PCB）做外部验证，工具原始判定 7 块全部 FAIL，
人工逐条复核后发现主要问题不是"板子坏了"，而是**判定口径把不同性质的对象放在同一套规则里检查**。
这一版按"先分类、再检查、判不了就说判不了"重做判定：

### 判定语义（不调阈值）

- 新增 `INDETERMINATE`（不可判）结论与退出码 `4`：没有已证实的缺陷、但有检查项这次判不了时，
  不再硬判 FAIL。artwork 被门控时，结论从 `PASS_WITH_WARNINGS`/`FAIL` 改为不可判，
  报告首屏单独列出"不可判项"，明确"不等于通过"。
- 门控降级目标从 warn 改为 info：模型失效导致的短路/开路不再以 warn 呈现，避免被读成"大面积短路"。

### 角色语义（新增 `signoff/roles.py`）

先给器件和焊盘打角色标签，每条规则只检查自己该管的角色：

- 电气件：全套检查；
- 不贴/选贴件（`addIntoBom=false`）：不进 BOM 对账，焊盘仍检查（铜是真实存在的）；
- 测试点（TP/MT 且无焊盘号）：不进 BOM；
- 结构件/安装孔（封装名或"多焊盘全无焊盘号"）：不进 BOM，**跳过焊盘完整性检查**（孔环不是可焊焊盘）。

### 修掉的三类真实误报

- **BOM 对账读 `addIntoBom`**：SF32 核心板 20 条 `BOM_COMPONENT_MISSING` 全是安装孔/测试点/选贴件，
  现在排除并以 `BOM_SCOPE_EXCLUDED`（info）明示排除清单。
- **结构孔不再当缺铜焊盘**：LCD 板 18 条 `ARTWORK_PAD_INCOMPLETE/POSITION` 全落在四角结构孔，
  现在按角色跳过；同一坐标的多个空号焊盘按坐标去重，避免同一个闪光被重复匹配。
- **无焊盘号模块改封装级匹配**：68 脚模块逐焊盘就近匹配会刷出 0.1–1.4mm 假偏移，
  现在整颗封装做点集匹配，只有"无闪光焊盘 >20% 或偏移 >1mm 焊盘 >20%"才报一条
  `ARTWORK_FOOTPRINT_POSITION`（warn）。

### 接口与回归

- `check` 新增 `--ignore-refdes` / `--ignore-code`：显式排除并记录（`SCOPE_IGNORED`，info），不静默少检。
- 新增 `tools/board_regression.py`：在带标签的板集上统计**误报率 / 漏判率 / 不可判**，
  输出 `regression.md`；退出码 2 表示存在误报。
- 新增 `docs/verdict-standard.md`（投板判定标准）：三层可分性、四种结论、角色语义、
  放行清单、已知误报表、回归方法。
- 新增 `test_signoff_roles.py`（16 个用例）：角色分类、BOM 口径、结构孔跳过、封装级匹配、三态结论。

回归结果：干净板 `PASS 0 条`，缺陷注入基准 **40/40 召回**，用例 152 → **168** 全绿。

## v0.4.1（2026-12-08）

用一块朋友分享的真实 2 层控制板做外部验证，修掉两处"证据对但结论口径不准"的问题：

- 新增 `ARTWORK_POUR_CONNECTED`（warn）：网络在纯铜图元模型里分裂成多块、但所有焊盘都是
  金属化孔且四周被铺铜包围时，判为"铺铜直连建模边界"，不再报 `ARTWORK_OPEN` 开路 error；
  该板 12 块 GND 从 error 降为 warn，结论由 `FAIL` 变为 `PASS_WITH_WARNINGS`。
- 新增 `CPL_POSE_ORIGIN_MISMATCH`（info）：器件位姿属性与焊盘几何中心差 >1mm、而 CPL 与
  焊盘几何一致时，判位姿源离群，位置校验以焊盘几何为准（该板 U10 10.668mm 由 warn 降为 info）。
- 改进只影响"口径"，不影响召回：干净板仍 `PASS 0 条`，缺陷注入基准 40/40。
- 脱敏实测记录：`docs/evidence/real-board-pour-cpl.md`（工程名/路径/账号已脱敏，原件不入库）。

## v0.4.0（2026-12-08）

在 v0.3.0 之上，把“判定可信度”和“评审可用性”补实：门控从 2 条规则扩到 4 条、缺陷注入基准扩到 40 个变异体、报告加“模型与置信度”面板、MCP 增加批量工具。

- 门控根因排查：十块样例板中 7 块的 artwork 短路结论被降级。定位到"孔跨层采样歧义 + 合并级联放大"，
  四种改法（区域进栅格 / 精确像素采样 / 4 邻域 / 歧义孔跳过）均无法在保持召回的前提下解决；
  下一版改为"平面层感知建模"（区域 + 挖空 + 热焊盘语义）。记录见 `docs/evidence/multilayer-boards.md` 第 2.1 节。

- `check --resolution`：artwork 栅格分辨率可调（默认 0.05mm），稠密板用 0.025 复核可疑短路；
  `batch` 与 MCP `signoff_check_package` 同步支持。0.01mm 局部复核结论：
  `C6 + D5` 是栅格取整假短路，`$1N201895 + GND` 是平面层建模问题。
- 新增 `docs/evaluation.md`（评审速览）：13 块工程实测、40/40 基准、性能与已知边界一页汇总。

- HTML 报告新增「模型与置信度」面板：栅格分辨率与网格、各层铜连通块数、门控降级原因、
  多 Board 工程范围一目了然；报告不只给结论，也摊开这一轮判定的前提。

- 缺陷注入基准扩到 40 个变异体 / 15 类：新增叠层铜层缺失、IPC-356 覆盖不足、焊盘坐标偏移、多 Board 工程四类，
  召回仍为 40/40；快照见 `docs/benchmark.md`。

- artwork 诊断统计：报告新增 G36 铺铜区域数、单层最大铜岛占比、孔跨网络采样比例
  （样本板 0/110、H616 板 661/877、ZU15EG 板 4252/6442），用于判断平面层建模可信度；
  只做统计、不改判定。

- 门控规则补齐：新增「一条短路牵连 3–7 个网络」与「孔跨网络采样比例 >30%」两条降级规则；
  报告 stats 始终记录 `artwork_hole_conflict_ratio`，面板可直接看到。

## v0.3.0（2026-12-08）

在 v0.2.0 之上，把「能不能上多层板」和「大工程跑得快不快」补实。

### 多层板（4 / 6 / 8 层）

- 内层铜参与连通性建模（`inner1..inner6`）：四层/六层/八层各自做连通块标记，金属化孔负责跨层合并。
- 多层声明改成 `STACKUP_MULTILAYER_ASSUMPTION`：写清“通孔连通所有铜层”的假设与盲埋孔边界，不再声称只建模顶层与底层。
- 实测（用户提供的样例工程，工程与制造包不入库，明细见 `docs/evidence/multilayer-boards.md`）：
  - 4 层：H616 开发板 PASS_WITH_WARNINGS（warn 6）；超级电容点焊机 FAIL（error 1）；线圈板导出物为空时如实报规模 0 并告警。
  - 6 层：FPGA 核心板 FAIL（error 2，源侧拓扑差异需人工确认），8.7s。
  - 8 层：ZU15EG 核心板 PASS_WITH_WARNINGS（巨型短路按建模失效降级），49.8s。
- 多 Board 工程导出回退：大工程最多等 60s 枚举 PCB；仍为空则先打开 Board 再枚举；多 Board/多 PCB 写清单警告，不再 `NO_PCB_FOUND`。
- 十个样例板（4 层 ×6、6 层 ×2、8 层 ×2）全部完成导出与判定：8 块 PASS_WITH_WARNINGS、2 块 FAIL（源侧拓扑差异）；多数多层板的 artwork 短路结论被门控降级，报告里明确写“本轮不对 artwork 下结论”。
- 多 Board 工程按「单 PCB 子集」检查：报 `MULTI_BOARD_PARTIAL`（warn），跳过项目级 S1↔S2 对账，artwork 改用 PCB 焊盘划分；09_RK3588_8L 由误报 FAIL（error 8）修回 PASS_WITH_WARNINGS（warn 9）。

### 性能

- 焊盘闪光查询改 1mm 网格索引；铺铜归属改按包围盒批量栅格判定，并保留“同一位置可属多块铺铜”的语义。
- 215mm 级 4 层板 45s → 8.8s；8 层板 291s → 49.8s；CH224K 核心签核 194–245ms → 120–140ms；基准平均 88ms。
- 新增 `RASTER_RES_COARSENED`：板面积超过像素上限时自动放粗栅格，并在报告里显式声明。

### 判定安全

- 通孔焊盘覆盖率取外层最大值，修复“内层无独立闪光被误判漏画焊盘”。
- 门控新增「巨型短路」规则：单条短路牵连 ≥8 个网络时判为平面层/铺铜隔离带建模失效，整体降级并说明原因。
- 同一引脚号多焊盘（拨码开关公共脚）按坐标就近配对，修复坐标误报。

### 接口与工程

- CLI 新增 `explain` 子命令：离线查问题代码含义（单查 / 列全部 / `--json`）；代码表抽到 `signoff/codes.py`，与 MCP 的 `signoff_explain_codes` 共用同一份数据。
- 评审期复跑记录 `docs/results.md`；在线示例报告（GitHub Pages，生成脚本 `tools/build_pages.py`）。提交前自检与提交清单随交付文档提供，不随仓库。
- CI 增加 concurrency（同分支新提交取消旧任务）与 `docs/ci.md`（开发期降噪、分支模型）。
- 用例 141 个；仓库自检脚本强制“文档用例数 = 实际用例数”。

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

- 多层板显式声明：铜层数超过 2 层时额外报 `STACKUP_MULTILAYER_ASSUMPTION`（warn），不再给出“看起来完整”的 PASS。
- 导出可重复性：收尾按 PID 差集结束本次拉起的无窗口 `lceda-pro` 进程，避免残留进程占住单实例锁导致下一次导出超时；超时错误直接给残留进程数与关闭命令。

### 集成与演示

- `integrations/`：Claude Desktop / Cursor / VS Code 三份 MCP 宿主配置与接入说明。
- 多厂商接入记录：DeepSeek `deepseek-flash` 与豆包 `doubao-seed-2-1-lite-260915` 各一条模型自决调用记录，见 `docs/evidence/`。
- 演示材料：使用手册（中文 `docs/usage.md` 与英文 `docs/usage.en.md`，30 分钟从装环境到读报告）；演示分镜、录屏提词卡与提交页文案随交付文档提供，不随仓库。
- 文档图：板面证据图、定位图、HTML 报告截图、一页签核单实图，全部由真实产物渲染。

### 工程

- CI：GitHub Actions 在 Windows / Ubuntu × Python 3.10 / 3.13 上跑单元测试、`selftest` 与 `benchmark`。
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
- MCP：stdio 服务 `tapeout-signoff`，五个工具（`signoff_check_package`、`signoff_collect`、`signoff_benchmark`、`signoff_explain_codes`），读写边界限制在 `--allowed-root` 与 `--out-root` 内。
- 文档：中文 README、英文 README、设计实现、目标验收表。

## 已知限制（截至 v0.4.0）

- 只判铜层连通性，不做阻抗、线宽、间距等规则检查。
- 多层板按“通孔连通所有铜层”建模：内层参与连通性计算，但盲孔、埋孔、背钻未建模。
- 8 层大面积板耗时约 35s（已按层并行栅格化；早期为 50s）。
- 旋转校验依赖 `components.json`，缺失时该组检查降级。
- 0.05mm 栅格（大板超过像素上限时会自动放粗）可能漏掉更细的颈缩。
- 铺铜建模对异形铜不总是适用，命中门控时只给提示、不下结论。
- IPC-356 覆盖率不足时只对交集对账，未覆盖部分的开路只能由 artwork 侧证明。
- 真实工程验证：3 块 2 层 + 3 块 4 层 + 1 块 6 层 + 1 块 8 层；异常与回归测试依赖单块冻结样本。
