# 使用手册：从零到出自己的签核报告

面向第一次用这块工具的人。English version: [usage.en.md](usage.en.md).跟着做完大约 30 分钟，其中等待安装和导出占大半。命令默认在仓库根目录执行。

## 0. 你需要什么

| 项 | 要求 | 说明 |
| --- | --- | --- |
| 系统 | Windows 10/11 | 导出必须在本机能跑嘉立创EDA 专业版 |
| 嘉立创EDA | 专业版（免费） | 默认装在 `C:\Program Files\lceda-pro\`，装别处就设 `LCEDA_CLI` |
| Python | 3.10 以上 | 只用标准库 + numpy / pillow / mcp |
| 工程 | 一个 `.eprj3` 工程 | 第一次建议先拿仓库内置样本跑通，再上自己的工程 |

## 1. 装好环境（约 5 分钟）

```powershell
git clone https://github.com/liwei669/jlc-tapeout-signoff.git
cd jlc-tapeout-signoff
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m signoff --version
```

最后一行应打印 `tapeout-signoff 0.13.0`。装依赖时如果卡在下载，换国内镜像：
`pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`。

## 2. 先不打开 EDA：离线跑一遍（约 2 分钟）

仓库里冻结了一块真实板的完整制造包，离线命令全部只用它：

```powershell
python -m signoff selftest      # 好板应当 PASS、0 条问题
python -m signoff check signoff/fixtures/ch224k
python -m signoff benchmark     # 40 个注入缺陷，应 40/40 命中
```

`check` 会在包旁边生成 `report/` 目录：`report.json`、`report.md`、`index.html`、`board.png`。先打开 `index.html` 看结论与逐条问题，再点开 `board.png` 看板面定位（绿圈=有铜、灰叉=缺铜、红环=问题）。

这一步跑通，说明环境没问题，后面只是换成你自己的工程。

## 3. 在自己的工程上跑（约 10 分钟，含导出等待）

### 3.1 先在 EDA 里确认工程能正常打开

用专业版打开要签核的 `.eprj3`，确认原理图与 PCB 都在、没有未保存的修改，然后关掉 EDA（避免单实例锁冲突）。

### 3.2 导出制造包

```powershell
python -m signoff collect "D:\boards\我的板子\我的板子.eprj3" --out out\signoff
```

它会做的事：复制工程副本 → 逐个调用官方扩展 API 导出 → 前后各做一次 SHA256 快照。**原工程不会被改**，导出成功时输出里会有 `"original_unchanged": "True"`。

产物在 `out\signoff\<工程名>-<时间戳>\package\`：Gerber、钻孔、IPC-356、CPL、BOM、叠层、焊盘、原理图网表，外加 `manifest.json`（每个文件的 SHA256 与耗时）。

首次导出约 35–50 秒，属正常；连续导出时工具会自动清理自己拉起的 EDA 进程。

### 3.3 签核

```powershell
python -m signoff check "out\signoff\<工程名>-<时间戳>\package"
```

输出形如：

```text
工程：我的板子
结论：PASS_WITH_WARNINGS  warn=3
  [warn   ] CPL_POSITION_MISMATCH  U4   @(22.10,15.30) U4 贴片坐标与 PCB 位姿相差 2.350mm（超出 1mm，需确认封装原点）
json: ...\report\report.json
md: ...\report\report.md
html: ...\report\index.html
png: ...\report\board.png
pdf: ...\report\signoff.pdf
crops: ...\report\crops
```

### 3.4 一次签核多块板

投板往往一次十几块板，用目录批量跑，逐块报告 + 一张汇总表：

```powershell
python -m signoff batch "out\signoff" --out out\batch
```

它会递归找出所有含 `gerber.zip` 与 `ipc356a.txt` 的目录（也可以直接给单个包），逐块完整签核，输出：

| 产物 | 说明 |
| --- | --- |
| `batch-summary.md` | 汇总表：每块板的结论与 blocker/error/warn/info 计数，失败板列出前几条问题 |
| `batch-summary.json` | 机器可读版本，便于接 CI 或看板 |
| `<工程>/report.*` | 每块板自己的完整报告（json/md/html/board.png/signoff.pdf/crops） |

退出码与单块一致：全部通过 0、有块失败 2；加 `--strict` 时任一块有 warn 也算失败。

## 4. 怎么读报告

以注入了一条桥连（不该有的短路）的 CH224K 为例，`index.html` 打开后是这样——顶部是结论徽标与输入规模：

![HTML 报告顶部](assets/report-html.png)

往下拉是「判定明细」和「问题定位图」，每条 blocker/error 一张放大图，图上带焊盘网络着色、位号与网络名：

![问题定位图](assets/report-crops.png)


### 4.1 先看结论

| 结论 | 含义 | 你该做什么 |
| --- | --- | --- |
| `PASS` | 没有发现问题 | 可以直接出包 |
| `PASS_WITH_WARNINGS` | 只有提示，没有 error/blocker | 逐条看 warn，确认是否封装原点、改名、覆盖率这类已知口径差异 |
| `FAIL` | 有 error 或 blocker | 投板前必须处理或明确接受风险 |
| `UNKNOWN` | 流程自身异常（例如制造包缺文件） | 看 `SIGNOFF_CRASH` 的说明，先修工具输入 |

退出码便于接流水线：`0` 通过、`2` 板子不合格、`3` 结论未知、`1` 工具自身出错。

### 4.1.1 先看结论，再看可不可投

| 结论 | 退出码 | 含义 |
| --- | --- | --- |
| `PASS` | 0 | 没有 blocker/error/warn，可以投 |
| `PASS_WITH_WARNINGS` | 0 | 只有 warn，逐条确认后可投 |
| `INDETERMINATE` | **4** | 没有已证实缺陷，但有检查项这次判不了（如平面层建模失效），必须人工确认后才能投 |
| `FAIL` | 2 | 有 blocker/error，不能投 |

报告首屏的「不可判项」不是通过，也不是失败。判定标准全文见 `docs/verdict-standard.md`。

## 4.2 再看问题代码

| 代码 | 级别 | 常见原因 | 处理 |
| --- | --- | --- | --- |
| `ARTWORK_SHORT` | blocker | 两个不同网络被铜连成一块 | 查 Gerber 是否桥连、铺铜是否压错网络 |
| `ARTWORK_OPEN` | error | 同一网络在 artwork 上断开 | 查线宽、过孔环、焊盘是否漏闪光 |
| `ARTWORK_PAD_POSITION` | error | 焊盘闪光位置与 IPC 坐标差 >0.05mm | 多半是层偏移或坐标导出错，重导一次再看 |
| `ARTWORK_PAD_INCOMPLETE` | error | 焊盘上没有自己的闪光（覆盖率 <25%） | 查阻焊/焊盘层导出是否缺 |
| `CPL_ROTATION_MISMATCH` | error | 贴片旋转角与 PCB 位姿不一致 | 会贴错方向，必须改 CPL |
| `CPL_POSITION_MISMATCH` | warn | 封装原点口径差 | 大封装天然差几毫米，人工确认即可 |
| `S1_S2_TOPOLOGY_MISMATCH` | warn/error | 原理图与 PCB 端点连接不一致 | 按位号核对 |
| `IPC_COVERAGE_PARTIAL` | warn | IPC-356 没覆盖全部引脚（平面网络常无测试点） | 只对交集负责，其余看 artwork |
| `ARTWORK_MODEL_LOW_CONFIDENCE` | warn | 铺铜/异形铜让连通性模型不适用 | 当轮不下结论，需人工确认 |
| `STACKUP_MULTILAYER_ASSUMPTION` | warn | 多层板按“通孔连通所有铜层”建模，盲埋孔未建模 | 有盲埋孔时跨层结论人工复核 |
| `MULTI_BOARD_PARTIAL` | warn | 多 Board 工程只导出了其中一个 PCB | 跳过项目级网表对账；需要完整对账请按 Board 分别导出 |
| `RASTER_RES_COARSENED` | info | 板面积过大，栅格分辨率被自动放粗 | 细颈判定能力下降，必要时切区域签核 |

查单个代码：`python -m signoff explain ARTWORK_SHORT`；列出全部：`python -m signoff explain`（离线，不需要 MCP 宿主）。

### 4.2.1 可疑短路复核：改用更细栅格

默认栅格 0.05mm。稠密板（BGA、DDR 总线）上如果怀疑某条短路是像素取整造成的假阳性，
可以用更细的栅格重跑一次对比：

```powershell
python -m signoff check out\signoff\<工程>-<时间>\package --resolution 0.025
```

报告 `stats.artwork.resolution_mm` 会记录实际分辨率。判定不变时说明是结构问题；
更细栅格下消失的，多半是像素取整造成的假短路。批量与 MCP 用同一口径：
`batch <目录> --resolution 0.025`、MCP `signoff_check_package(..., resolution_mm=0.025)`。

### 4.2.2 多层板的读法

- `STACKUP_MULTILAYER_ASSUMPTION`（warn）表示按"通孔连通所有铜层"建模，盲孔/埋孔未建模；
- `MULTI_BOARD_PARTIAL`（warn）表示工程含多个 Board，本包只覆盖其中一个 PCB；
- `ARTWORK_MODEL_LOW_CONFIDENCE`（warn）表示本轮 artwork 结论被门控降级，需人工复核铺铜；
- 报告「模型与置信度」面板会给出 **孔跨网络采样比例**（如 661/877）：比例高说明平面层/铺铜
  建模可信度低，这时 artwork 结论要人工复核，其余检查（源侧网表、IPC 覆盖、坐标、CPL/BOM）仍然可信。

### 4.3 按坐标回到 EDA 里定位

每条 error/blocker 都带 `@(x, y)` 毫米坐标与位号引脚，两种用法：

1. 打开 `report/crops/crop-XX.png`：以问题点为中心 3mm 窗口的 4 倍放大图，直接看铜的形状；
2. 在嘉立创EDA PCB 编辑器里用坐标跳转/测量工具定位到同一坐标，对照实际布局。

`board.png` 适合看整体，`crops/` 适合看细节，两者是同一份数据的两种尺度。

### 4.4 一页签核单

每次签核还会生成 `signoff.pdf`：A4 一页，依次是结论徽标与问题计数、规模统计、板面图、问题清单（最多 14 条）、
问题定位图、输入文件 SHA256。硬件团队评审签字、进项目文件夹归档就用它，内容是 `report.json` 的同源渲染。

一页签核单长这样（注入桥连的 FAIL 报告，实际 PDF 为 A4）：

![一页式签核单](assets/signoff-pdf.png)

流水线里想“零告警才放行”，给 `check` 加 `--strict`：有 warn 也返回退出码 2。

### 4.5 离线证据包

要把结论发给同事评审、或提交给板厂归档，给 `check` 加 `--bundle`：

```powershell
python -m signoff check "out\signoff\<工程>-<时间>\package" --bundle
```

报告目录里会多一个 `signoff-bundle-<工程>-<时间>.zip`（样本约 326 KB），结构：

| 内容 | 说明 |
| --- | --- |
| `manifest.json` | 结论、问题计数、生成时间、每个文件的 SHA256、复现命令 |
| `README.txt` | 给收包人的说明：目录结构、怎么复核、边界 |
| `report/` | report.json / report.md / index.html / board.png / signoff.pdf / crops/ |
| `package/` | 本次判定用的制造包原件，可在任何装有本工具的机器上重跑复核 |

对方不需要 EDA 与 Python 就能看结论；要复核判定，对解压出来的 `package/` 重跑一次 `check`，结论应与清单一致。

### 4.6 不安装也能先看效果

在线示例报告：https://liwei669.github.io/jlc-tapeout-signoff/ 

那是对内置真实制造包注入一条桥连后，工具实际给出的 FAIL 报告：结论、判定明细、定位图、输入哈希都在页面上，纯静态、不需要安装任何东西。看完再决定是否在本机跑。

## 5. 接进 AI 宿主（可选，约 5 分钟）

服务是标准 stdio MCP，配置见 [`integrations/`](../integrations/README.md)。以 Claude Desktop 为例：把 `integrations/claude_desktop_config.json` 里的占位路径改成本机仓库路径，合并进 `claude_desktop_config.json`，重启宿主。

之后可以直接问：

- 「对 `out\signoff\xxx\package` 做投板签核，告诉我 blocker 有几条」
- 「把 `ARTWORK_PAD_POSITION` 的中文含义和常见原因列出来」
- 「用内置样本跑一次缺陷注入基准，召回率多少」

工具的读写边界由服务启动参数控制：只能读 `--allowed-root` 里的路径、只能写 `--out-root` 里的路径。

## 6. 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `REQUEST_TIMEOUT` / 导出卡住 | 上次导出残留的 `lceda-pro` 进程占住单实例锁 | 按报错里的命令关掉残留进程再跑；工具收尾已会自动清理本次拉起的进程 |
| `工程不存在` / 退出码 1 | 路径拼错或不在本机 | 用绝对路径，注意中文与空格要加引号 |
| `IPC_COVERAGE_PARTIAL` | IPC-356 是测试点文件，平面网络常无测试点 | 属正常现象，只对交集负责，其余看 artwork 结论 |
| 旋转没被检查 | 制造包里没有 `components.json` | 导出时不要跳过器件位姿；缺失时只做位号与坐标级对账 |
| 结论是 `ARTWORK_MODEL_LOW_CONFIDENCE` | 该板铺铜写法让连通性模型不可靠 | 按提示人工确认，不要把它当成通过 |
| 中文路径导致读不到 | 部分 PyPI 依赖对路径编码敏感 | 工程与输出目录尽量用纯 ASCII 路径 |
| 想重新导出但不想覆盖旧包 | 每次导出生成带时间戳的新目录 | 旧包可以保留，`check` 只读 |

## 7. 仓库结构

```text
signoff/            判定逻辑（导出、解析、栅格、拓扑、报告）
signoff/js/         嘉立创EDA 扩展脚本，每个产物一个
signoff_mcp.py      stdio MCP 服务
test_signoff_*.py   175 个离线单元测试
tools/repo_audit.py 仓库一致性自检（文档链接/数字/版本/脱敏）
demo/               演示与预演脚本
docs/               设计实现、验收表、实测证据
integrations/       Claude Desktop / Cursor / VS Code 的 MCP 配置
```

## 8. 学完自检

- [ ] `python -m signoff selftest` 输出 `PASS  无问题`
- [ ] 能说清 `collect` 与 `check` 各自做什么、产物在哪
- [ ] 能打开 `index.html` 并按 `crops/` 里的放大图在 EDA 里定位一条问题
- [ ] 知道 `PASS_WITH_WARNINGS` 与 `FAIL` 的区别，以及退出码含义
- [ ] 能解释「IPC-356 只能证明导出器认为它对」这句话
- [ ] （可选）宿主里能成功调用 `signoff_check_package`

全部打勾，说明已经能独立使用这个工具了；需要跑一遍全部示例时执行 `demo\run_demo.ps1 -Offline`。
