# 录屏提词卡

用途：录制时贴在屏幕边上，照着敲、照着念。5 分钟分镜以 `docs/demo-script.md` 为准，本卡只放现场要用的东西；顺序即拍摄顺序，不跳镜头。

## 录前 60 秒检查

1. 仓库根目录打开 PowerShell，激活环境：`.\.venv\Scripts\Activate.ps1`。
2. `python -m signoff --version`，必须出现 `tapeout-signoff 0.4.0`。
3. `python -m signoff selftest`，必须出现 `PASS  无问题`。
4. `python demo\mutants_demo.py`，必须出现 4 次 `结论：FAIL`：`blocker=1`、`error=53 warn=102`、`error=2`、`error=1`。
5. 终端宽度 120 列以上（`$Host.UI.RawUI.WindowSize.Width` 应 ≥120），1920x1080 下字号保证 13px 等效可读。
6. 工程放哪都行，但**录屏最好用副本**：把整个工程文件夹（`.eprj3` 与 `pcb/`、`sch/` 一起）复制到 `C:\boards\CH224K\`，`.eprj3` 同步改名成 `CH224K.eprj3`；这样命令行与产物目录里不出现原始工程名。不想复制也行，直接对原工程跑 `collect`（它自己会再复制一份工作副本，原工程零改动）。
7. 录前先跑一次预演，它会真实导出并把 1:35 要用的命令打印成相对路径，直接复制：
   `powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1 -Project "C:\boards\CH224K\CH224K.eprj3"`
8. 第二块板的包要在 `out\signoff\多层控制板-<时间>\package`；没有就录前把上次导出目录整个拷进来（`check` 只读，不改包）。
9. 关掉含私人路径的窗口：资源管理器、聊天工具、编辑器里的其它工程。
10. 预设四个窗口：`report.md`、`index.html`、`board.png`、`docs\benchmark.md`，切换不等加载。
11. 多厂商镜头可选：`docs\evidence\multivendor\` 下两份记录已入库，现场直接打开，不必重跑模型。

## 主表：照着敲、照着念

| 时间 | 我要敲的命令 | 屏幕上必须出现的行 | 我要说的话（直接念） | 出错时的替代动作 |
| --- | --- | --- | --- | --- |
| 0:00 | `python -m signoff --help` | `{collect,check,selftest,benchmark}`、`collect             导出制造包（Gerber/钻孔/CPL/BOM/IPC-356/叠层/网表）`、`check               对工程或制造包执行签核` | 投板前要回答的不是设计合不合规，而是板厂照这包文件做出来的板子，连接是不是图纸那个样子。DRC 和 IPC-356 都在 EDA 里，导出器错了两边一起错。 | 终端没输出：直接报四条子命令（导出、签核、自检、注入基准），不补敲。 |
| 0:25 | `python -m signoff collect C:\boards\CH224K-PD-多快充协议诱骗模块.eprj3 --out out\signoff` | `"original_unchanged": "True"`、`"warnings": []`、`制造包：...\package`、`清单：...\manifest.json` | 一条命令完成导出：先复制工程副本，再逐个调用官方扩展 API，一个产物一次调用，失败只重试这一步；前后各做一次哈希，原工程零改动。 | 超时或报错：停三秒说「导出是外部依赖，会超时」，改跑 `demo\run_demo.ps1 -Offline`，后面镜头用内置快照。 |
| 1:35 | `python -m signoff check "out\signoff\CH224K-PD-多快充协议诱骗模块-<时间>\package"` | `工程：ch224k`、`结论：PASS  无问题`、`json:`、`md:`、`html:`、`png:`、`pdf:` | 好板必须干净。三源按器件端点拓扑判等：两极元件不看脚号，网络名字不同也不算差异。证据图里绿圈是焊盘上有铜，红环才是问题，这张图给硬件工程师定位用。 | 结论不是 PASS：换回内置快照 `python -m signoff check signoff/fixtures/ch224k`，口播「用仓库内置同板快照」。 |
| 2:25 | `python demo\mutants_demo.py` | `可用变异体：40 个`、`结论：FAIL   blocker=1`、`[blocker] ARTWORK_SHORT`、`结论：FAIL   error=53 warn=102`、`结论：FAIL   error=2`、`结论：FAIL   error=1`、4 次 `命中：是` | 往内存里的图元注入四类典型缺陷：桥连、整层偏 0.2mm、漏一个焊盘闪光、CPL 转 180 度。不改工程、不改制造包，跑完立刻还原；命中判定是出现该类型允许的代码，不是随便报一条。 | 某条变成 PASS：不解释、不重跑，按实际输出讲，再切 `docs\benchmark.md` 的 40/40 说明整体召回。 |
| 3:30 | `python -m signoff benchmark --out out\benchmark` | `干净板：PASS  问题 0 条  error/blocker 0 条`、`变异体：40  命中 40  召回 100.0%`（耗时不念固定值，以屏幕为准）、`  layer_shift      8/8  100%`、`  short_bridge     4/4  100%` | 单个例子不算证据，所以有缺陷注入基准：40 个单点变异体，覆盖 15 种缺陷类型，召回 100%，干净板 0 误报。 | 命中数少于 40：如实念屏幕数字，说「这条我复跑确认」，不编原因。 |
| 4:05 | `python -m signoff check "out\signoff\多层控制板-<时间>\package"` | `结论：PASS_WITH_WARNINGS  info=1 warn=4`、`[warn   ] IPC_COVERAGE_PARTIAL`、`76.9%`、`[warn   ] CPL_POSITION_MISMATCH        LCD1.` | 同一套命令对另一块真实板给出判定：43 网络、158 焊盘，结论是有条件通过。它的 IPC-356 只覆盖 76.9% 的引脚，工具只对交集负责并写进报告；3 条 CPL 坐标差是封装原点口径差，按提示不判错。 | 找不到包：先 `Get-ChildItem out\signoff` 看清实际目录名再粘贴；还没有就跳过换板，直接进 4:35。 |
| 4:35 | 不敲命令，切窗口：`docs\benchmark.md` → `index.html` → `board.png` | `layer_shift_top_+0.20_+0.00` 明细行、`index.html` 顶部的 verdict 与输入哈希表、`board.png` 上的绿圈与红环 | 每条变异体都有名字、期望代码、命中代码、耗时；HTML 报告给结论、规模、逐条问题、输入哈希，还有「模型与置信度」面板（分辨率/连通块/孔跨网络采样/门控原因）；PNG 给板面定位。 | HTML 加载慢：先讲 `report.md` 顶部结论，再切图。 |
| 4:50 | 不敲命令，停住不动 | `report.md` 底部边界说明（`短路/开路判定基于铜几何与钻孔`）、`README.md` 第 7 节已知限制 | 它只看铜层连通性，不做阻抗、线宽、间距规则；旋转校验依赖 components.json；0.05mm 栅格会漏更细的颈；铺铜/平面层建模在部分板上不适用，命中门控只给提示、不下结论；三块 2 层真实板一块干净通过、两块有条件通过，另外十块多层样例板是 9 块有条件通过、1 块源侧差异。 | 时间不够：只念三句——范围是铜层连通性、门控时不下结论、样本是三块真实板。 |

## 插播：异常处理（2:25 之后，约 25 秒）

| 我要敲的命令 | 屏幕上必须出现的行 | 我要说的话（直接念） |
| --- | --- | --- |
| `python demo\abnormal_demo.py` | `[blocker] SIGNOFF_CRASH`、`退出码：2`、`signoff.collect.CollectError: 工程不存在`、`退出码：1`、`退出码汇总：缺文件=2` | 制造包缺文件时不猜、不跳过，直接判「没签核成功」并留下原因；退出码分开，流水线才能区分板子不合格（2）和工具坏了（1）。 |

## 屏幕核对原文（照屏幕逐行对，均为本机实测节选）

0:25 的 `collect` 关键行（`files` 里带 `original_unchanged`，空告警为 `[]`，最后两行是路径）：

```text
"package_dir": "...\\package",
"manifest": "...\\manifest.json",
"original_unchanged": "True"
"warnings": []
制造包：...\package
清单：...\manifest.json
```

1:35 的好板签核：

```text
工程：ch224k
结论：PASS  无问题
json: ...\report.json
md: ...\report.md
html: ...\index.html
png: ...\board.png
pdf: ...\signoff.pdf
```

2:25 的四个变异体结论（节选，每个之间还有 `注入内容：` 与 `期望命中：` 两行）：

```text
可用变异体：40 个（benchmark 子命令会跑全部）
变异体：bridge_U3.A7__U3.A6
结论：FAIL   blocker=1
  [blocker] ARTWORK_SHORT              U2.4           @(5.35,3.00) artwork 上 2 个不同网络连成了同一块铜（短路）：DM + DP
变异体：layer_shift_top_+0.20_+0.00
结论：FAIL   error=53 warn=102
  [error  ] ARTWORK_PAD_POSITION       C1.2           @(8.35,4.78) 焊盘 C1.2 的 Gerber 闪光位置与 IPC 坐标相差 0.201mm（层偏/坐标导错）
变异体：pad_flash_missing_C1.2
结论：FAIL   error=2
变异体：cpl_rotate_C1_+180
结论：FAIL   error=1
  [error  ] CPL_ROTATION_MISMATCH      C1.            @(9.05,4.78) C1 贴片旋转角 0.0° 与 PCB 位姿 180.0° 相差 180.0°，会贴错方向
```

3:30 的基准摘要（节选，后面还有分类型表其余行与 `平均` 耗时）：

```text
基准样本：...\signoff\fixtures\ch224k
干净板：PASS  问题 0 条  error/blocker 0 条  <耗时> ms
变异体：40  命中 40  召回 100.0%  平均 <耗时> ms
  bom_drop         1/1  100%
  cpl_drop         1/1  100%
  layer_shift      8/8  100%
  short_bridge     4/4  100%
```

4:05 的换板结论（节选）：

```text
结论：PASS_WITH_WARNINGS  info=1 warn=4
  [warn   ] CPL_POSITION_MISMATCH        LCD1.          @(85.85,27.46) LCD1 贴片坐标与 PCB 位姿相差 16.510mm（超出 1mm，需确认封装原点）
  [warn   ] IPC_COVERAGE_PARTIAL         -              IPC-356 只覆盖 76.9% 的 PCB 引脚（113/149），拿它做整板对账会大量误报；本版只对交集做对账，坐标核对仍逐焊盘进行
```

插播的退出码（节选）：

```text
  退出码：2
  signoff.collect.CollectError: 工程不存在：...
  退出码：1
退出码汇总：缺文件=2（期望 2，判为板子文件不合格） 路径错=1（期望 1，工具自身出错）
```

## 口播禁区

- 不说「工业级」「零缺陷」「完全替代 DRC」；PASS 只代表这一包制造文件与设计意图一致，不代表工艺能力。
- 不展示 `.env`、任何 key、私人目录、完整 BOM 值与网表全文。
- 不剪掉失败与降级镜头：异常处理、门控降级、PASS_WITH_WARNINGS 都要留在成片里。
- 不把「召回 100%」念成「板子 100% 通过」：召回是检出率，不是良率。
- 不说「AI 自动修板」「自动改设计」：本工具只做判定与定位，改设计是人做的事。
- 不念屏幕上没有的数字；耗时、命中率、覆盖率一律以当次输出为准。

## 翻车预案

| 症状 | 现场动作 | 顺口一句 |
| --- | --- | --- |
| EDA 导出超时或报错 | 停三秒，改讲设计目标，再跑 `powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Offline` | 导出依赖本机 EDA，是外部环节；签核本身离线可复现，我用内置快照把后面的镜头走完。 |
| 模型接口不通或没有 key | 只拍协议级演示 `python demo\mcp_client_demo.py`，或直接打开 `docs\evidence\multivendor\` 的记录 | 协议级调用已经跑通，模型侧只换适配器，这里不演报错。 |
| 某块板目录名太长、找不到 | `Get-ChildItem out\signoff` 看清实际目录名，复制粘贴，别手打 | 时间戳目录我直接粘贴，避免敲错。 |

## 提交页文案（草稿）

### 仓库简介（≤60 字）

从嘉立创EDA工程一键导出制造包，把 Gerber 反推成物理铜连通性，与设计网表做四源对账，输出带坐标的投板签核报告。

### 视频简介（3–4 行，最后一行带话题标签）

```text
一条命令把嘉立创EDA工程导出成制造包，再把 Gerber/钻孔/CPL/BOM/IPC-356 与设计网表做四源对账，输出带坐标的签核报告。
内置真实 CH224K 制造包，40 个缺陷注入变异体召回 40/40；三块 2 层真实板：1 块 PASS、2 块 PASS_WITH_WARNINGS；另有十块多层样例板（9 块有条件通过、1 块源侧差异）。
支持 MCP：DeepSeek 与豆包两家模型各自决定调用签核工具，记录见 docs/evidence/multivendor/。
#嘉立创EDA AI生态热身赛 #嘉立创EDA CLI API AI硬件开发工具生态热身赛
```

### 评委可能问的三个问题

| 问题 | 一句话回答 |
| --- | --- |
| IPC-356 已经能校验，为什么还要反推 Gerber？ | IPC-356 是导出器自己生成的，导出器错了它跟着错；只有从 Gerber 与钻孔反推物理铜连通性，才能证明板厂做出来的板子连对了。 |
| AI 在哪里？模型是不是只是调个工具？ | 判定是确定性的，AI 的位置是调度与解释：MCP 让任意宿主与模型自己选工具、传参数，DeepSeek 与豆包各自独立调通，换厂商只换适配器。 |
| 为什么只有一块板 PASS，是不是误报多？ | 不是误报：一块板的铺铜形状让连通性建模不适用，工具主动降级为「当轮不下结论」；另一块 IPC-356 只覆盖 76.9%，只对交集对账。 |

## 本卡数字的核对来源

- `docs/benchmark.md`（2026-12-08 快照）：干净板 0 条、40/40、召回 100.0%。
- `docs/acceptance.md`：三块板结论、149 个 unittest、耗时口径。
- `docs/demo-script.md`：8 个镜头的时间轴与旁白要点。
- 本机复跑：`--version`、`selftest`、`check`（CH224K 与第三块板）、`benchmark`、`demo\mutants_demo.py`、`demo\abnormal_demo.py` 的终端原文。