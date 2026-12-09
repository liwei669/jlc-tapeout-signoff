# 嘉立创EDA 投板签核（Tapeout Sign-off）
[中文](README.md) | [English](README.en.md)

[![tests](https://github.com/liwei669/jlc-tapeout-signoff/actions/workflows/tests.yml/badge.svg)](https://github.com/liwei669/jlc-tapeout-signoff/actions/workflows/tests.yml)
[![demo](https://img.shields.io/badge/demo-online-2ea44f)](https://liwei669.github.io/jlc-tapeout-signoff/)
[![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%20%7C%203.13-blue)](#2-30-秒上手)
[![release](https://img.shields.io/github/v/release/liwei669/jlc-tapeout-signoff)](CHANGELOG.md)

> **IPC-D-356 测试点文件只能证明“导出器认为它对”。只有把 Gerber/钻孔反推成物理铜连通性（artwork 网表），才能证明「板厂真做出来是对的」。**

一条命令把嘉立创EDA工程导出成制造包，再把 Gerber、钻孔、CPL、BOM、IPC-356 与设计侧网表做四源对账，输出带坐标定位的签核报告。

命令行入口 `python -m signoff`，Python 包名 `signoff`，MIT 许可。

**在线示例报告**（不用装任何东西）：https://liwei669.github.io/jlc-tapeout-signoff/ —— 对内置真实制造包注入一条桥连后，工具实际给出的 FAIL 报告。

## 让 AI 自己装好、接好、帮你跑

把下面这段**整段**发给你的 AI（Claude Code / Cursor / Codex / DeepSeek 等能执行终端或接 MCP 的宿主），
它会自己把仓库装到本机、注册 MCP 服务，再对你要检查的工程或制造包执行签核并汇报：

```text
请帮我安装并接入“嘉立创EDA 投板签核”工具 tapeout-signoff：
1) 克隆 https://github.com/liwei669/jlc-tapeout-signoff 到本机，建 .venv 并安装 requirements.txt；
2) 运行 python -m signoff selftest 和 python -m signoff check signoff/fixtures/ch224k 确认环境可用；
3) 把仓库根目录的 signoff_mcp.py 注册为本机 MCP stdio 服务：command 用 .venv 里的 python，
   args 依次是 <仓库路径>/signoff_mcp.py --allowed-root <我的工程目录> --out-root <仓库路径>/out/mcp；
4) 然后用 signoff_check_package 检查我这个制造包/工程：<路径>；
   把结论、每条问题的坐标与代码解释给我，error/blocker 按风险排序。
```

把 `<我的工程目录>`、`<路径>` 换成实际路径即可。没有 MCP 的宿主也没关系：让 AI 直接跑
`python -m signoff check "<package 目录>"` 即可得到同样的报告。

人类自己一条命令装好（Windows 用 `.venv\Scripts\python`，macOS/Linux 用 `.venv/bin/python`）：

```bash
git clone https://github.com/liwei669/jlc-tapeout-signoff && cd jlc-tapeout-signoff
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m signoff selftest
```

MCP 配置（Claude Desktop / Cursor / VS Code 通用，路径换成实际值）：

```json
{
  "mcpServers": {
    "tapeout-signoff": {
      "command": "<仓库路径>/.venv/Scripts/python.exe",
      "args": ["<仓库路径>/signoff_mcp.py", "--allowed-root", "<你的工程或制造包目录>", "--out-root", "<仓库路径>/out/mcp"]
    }
  }
}
```

安全边界：`--allowed-root` 之外的文件不会被读取；只做签核（`signoff_check_package`）不需要装 EDA，
`signoff_collect` 才需要本机安装嘉立创EDA专业版。

## 30 秒了解

| | |
| --- | --- |
| **它回答什么问题** | 交给板厂的这包制造文件，做出来的板子连接是不是设计意图那个样子 |
| **和 DRC / IPC-356 的区别** | 那两个都在 EDA 内部、由同一个导出器生成；本工具从 Gerber/钻孔反推物理铜连通性，导出器错时能独立发现 |
| **数字** | 缺陷注入 40/40 召回、干净板 0 误报、205 个离线用例、单板完整产物 1.45–1.85s |
| **一条命令** | `python -m signoff selftest`（离线，不需要 EDA，不需要联网） |
| **产物** | 带坐标的 JSON/Markdown/HTML 报告、板面证据图、每条问题的 4 倍放大定位图、一页 A4 签核单 PDF、可归档的离线证据包 |
| **最近更新** | v0.10.0：铺铜按绘制顺序进入铜栅格（几何模型成为默认），11 块真实板 A/B 对比 0 块变差、2 块提升为 PASS；--no-regions 可回退；A/B 数据见 [region-model-ab](docs/evidence/region-model-ab.md) |
| **接口** | CLI 六条子命令（collect / check / selftest / benchmark / batch / explain）+ stdio MCP 服务 5 个工具（Claude Desktop / Cursor / VS Code 可直接接） |

- **只读**：导出前复制工程副本，前后各做一次 SHA256 快照，原工程零改动。
- **离线**：`check`、`selftest`、`benchmark` 只读制造包，不需要 EDA 在运行，也不需要联网。
- **可自证失效**：40 个真实缺陷注入变异体，召回 40/40，干净板误报 0 条。

## 判定标准：什么才算"可以投"

> **可以投 = 没有已证实的缺陷，并且没有"判不了"的检查项。**

四种结论，头一次把"工具算不出来"从"板子有问题"里拆出来：

| 结论 | 含义 | 退出码 | 能不能投 |
| --- | --- | --- | --- |
| `PASS` | 没有 blocker/error/warn | 0 | 可以投（设计源一致性意义上） |
| `PASS_WITH_WARNINGS` | 只有 warn，需人工确认 | 0 | 确认 warn 后可投 |
| `INDETERMINATE` | 没有已证实缺陷，但有检查项这次判不了 | **4** | 不能直接投：先人工确认"不可判项" |
| `FAIL` | 存在 blocker 或 error | 2 | 不能投 |

判定前先给器件和焊盘**打角色标签**，每条规则只检查自己该管的角色：

| 角色 | 判定依据 | 进 BOM 对账 | 查焊盘完整性 |
| --- | --- | --- | --- |
| 电气件 | 默认 | 是 | 是 |
| 不贴/选贴件 | PCB 属性 `addIntoBom=false` | 否 | 是（铜是真实的） |
| 测试点 | 位号 TP/MT 且无焊盘号 | 否 | 是 |
| 结构件/安装孔 | 封装名（MountingHole/NPTH/SMD_BD…）或多焊盘全无焊盘号 | 否 | 否（孔环不是焊盘） |
| 两脚对称件 | 电阻/电容/电感/无极性二极管 | 按 `addIntoBom` | 是（180° 旋转只提示） |

这套规则来自真实开源板的误报复盘：核心板 20 条"BOM 缺料"全是 `addIntoBom=false` 的安装孔/测试点/选贴件；
LCD 板 18 条"焊盘缺失"全落在四角结构孔；两块板还暴露了"多 Board 工程导出作用域读错 PCB"这个更底层的 bug。
**先判断对象是什么，再决定要不要检查。**

两条容易混淆的边界，也写进判定标准里：

- **没检查 ≠ 没问题**：缺网表/焊盘/IPC，或用 `--no-artwork` 只跑源侧时，报告给 `INDETERMINATE` 并列出
  `SIGNOFF_SCOPE_PARTIAL`；签核流程自身异常（缺必需文件等）给 `UNKNOWN`（退出码 3），不是板子的 FAIL。
- **身份不唯一就不能按位号推断**：真实板上有"一块板 12 个 C1"。这种板会先报 `DUPLICATE_REFDES_IDENTITY`，
  涉及这些位号的网表合并/分裂不判定；贴片文件改按坐标配对物理实例逐个检查。

严重程度按**对制造与功能的影响**定，不按"数据是否完美"定：

| 影响 | 级别 | 例子 |
| --- | --- | --- |
| 影响制造/连通/装配 | `error`/`blocker` → `FAIL` | 桥接、漏孔、焊盘缺失、贴片转错 |
| 影响局部/指示/可选器件 | `warn` → `PASS_WITH_WARNINGS` | LED 阴极孤立、局部去耦开路 |
| 数据卫生（不影响功能） | `warn` | 位号重复、BOM 与位姿命名不一致 |
| 模型边界判不了 | 不可判 → `INDETERMINATE` | 平面层/铺铜建模失效 |

报告首屏会直接给出这份放行清单的 7 行状态（通过 / 需人工确认 / 未执行 / 不通过），
不用读者自己拼结论。

物理连通性的默认模型是**几何模型**：铺铜区域按绘制顺序画进铜栅格（stats.region_model=geometry）。
回退到旧的虚拟铺铜节点模型用 --no-regions 或 SIGNOFF_ARTWORK_REGIONS=0。

完整的放行清单、已知误报表、回归方法见 **[投板判定标准](docs/verdict-standard.md)**。

## 1. 为什么不是又一个 DRC

投板前真正要回答的问题不是“设计是否合规”，而是“板厂照这包制造文件做出来的板子，电气连接是否与图纸一致”。这两件事的失败模式不同：

| | DRC/ERC | IPC-D-356A | 本工具 |
| --- | --- | --- | --- |
| 检查对象 | 设计规则（线宽、间距、环宽、阻焊等） | 焊盘归属网络 | 设计意图与制造文件的一致性 |
| 输入 | EDA 设计数据库 | 导出器自己生成的文件 | 设计源（S1/S2）加制造文件（Gerber、钻孔、CPL、BOM、IPC-356） |
| 判据 | 规则阈值 | 文件内部自洽 | 器件端点拓扑等价，加物理铜连通性 |
| 网络名 | 通常直接使用 | 导出器命名 | 不作为判据：改名、自动命名不影响结论 |

- DRC/ERC 对着同一份设计数据库跑，它不知道导出器会不会把层反了、把孔偏了、把焊盘闪光漏了、把 CPL 转错 90 度。
- IPC-356 由同一个导出器生成，导出器错它就跟着错，属于自证。
- Gerber/钻孔是真正交给板厂的东西，它是几何、不声明网络。要从几何反推出“哪些焊盘被铜连在一起”，才能与设计意图对照。

## 2. 30 秒上手

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt

# 1) 离线好板：用内置真实制造包跑一遍，不需要 EDA
python -m signoff selftest

# 2) 离线签核：直接对制造包执行，输出 json / md / html / png
python -m signoff check signoff/fixtures/ch224k

# 3) 缺陷注入基准：40 个变异体，统计召回、误报、耗时
python -m signoff benchmark
```

对真实工程要分两步做——第 2 步要用第 1 步打印出来的制造包路径，所以不能合成一条命令：

**第 1 步：导出**（本机需装嘉立创EDA专业版；工具会复制工程副本，原工程零改动）

```bash
python -m signoff collect "<工程.eprj3 路径>" --out out/signoff
```

跑完会打印两行，记下第一行：

```text
制造包：out/signoff/<项目>-<时间戳>/package
清单：out/signoff/<项目>-<时间戳>/manifest.json
```

**第 2 步：签核**（把上一步打印的 `package` 路径原样填进去；目录名带时间戳，不能预写死）

```bash
python -m signoff check "out/signoff/<项目>-<时间戳>/package"
```

一键跑通全部离线示例（不需要 EDA，含异常处理与退出码演示）：

```powershell
powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Offline
```

`check` 的实际输出：

```text
工程：ch224k
结论：PASS  无问题
json: ...\report.json
md: ...\report.md
html: ...\index.html
png: ...\board.png
```

退出码：`0` 通过（PASS 或 PASS_WITH_WARNINGS）；`4` 不可判（INDETERMINATE，有检查项这次判不了，需人工确认）；`2` 失败（有 error/blocker，或基准退化）；`3` 未知（签核流程自身异常）。`collect` 的工程不存在、CLI 找不到等工具错误返回 `1`。

第一次用请先看 [使用手册](docs/usage.md)（从装环境到读报告的完整流程）。

## 3. 三源同构

![分层结构](docs/assets/architecture.png)

上图是分层结构：左侧输入与解析、中间三源网表、右侧判据与产物。判定层不调用外部模型，
AI 宿主通过 MCP 调的是同一套判定。

```text
S1 原理图网表 ──┐
                ├─ 端点拓扑等价 ─┐
S2 PCB 焊盘 ────┘                │
                                 ├─ verdict（PASS / PASS_WITH_WARNINGS / FAIL / UNKNOWN）
S3 artwork 网表 ─────────────────┘
   ↑ Gerber/钻孔按 0.05mm 栅格反推铜连通性
S2.5 IPC-356 导出器交叉核对（覆盖率满 100% 时做全量，否则只对交集）
S4 CPL / BOM / 叠层 与 PCB 器件位姿对账
```

判等口径：**按器件端点判等价（拓扑等价），网络名不参与**。

- 每个来源的“网络到端点”映射写成若干端点集合。两极元件（电阻、电容、电感）当成一条边，端点记作 `C1.*`：真实板上原理图符号脚号 1/2 与封装焊盘 1/2 经常是镜像的，按脚号硬比会一次刷出几十条假的“开路+短路”。多脚器件（IC、连接器）仍按引脚号比。
- 两个来源等价，当且仅当“任意两个端点是否同网”完全一致；网络名可以完全不同：S1 叫 `VDD`、S2 叫 `+3V3`、IPC-356 叫 `$1N1175`，只要圈住的端点一样就是等价。
- 单引脚网络不参与等价判断；空名、`N/C`、`NC`、`no_connect` 等未知网络视为“没有连接声明”。
- 只有一边存在的网络报 `S1_S2_NET_ONLY_IN_ONE_SOURCE`（warn），常见于位号命名差异（原理图 `IN` 与 PCB `VIN`）。
- 过孔测试点是采样点，不是引脚，不参与网络比对。

S3 的物理反推：

![artwork 反推流程](docs/assets/artwork-pipeline.png)


1. 每层铜（top/bottom/innerN）按 0.05mm 栅格画成二值图，Gerber 的闪光、线段、多边形填充分别用圆、粗线、多边形落栅格。
2. 逐层做连通域标记（行游程加并查集，不依赖 scipy）。
3. 金属化孔把不同层的连通域并起来，非金属化孔不并。这是「钻孔偏了、漏了」能被抓到的原因。
4. 铺铜不直接进栅格：隔离带、热焊盘写法随导出设置变化，按多边形填色会假短路。铺铜按“它盖住的焊盘多数属于哪个网络”归属成一个虚拟节点，同网络焊盘与本网络铺铜重叠就并为同一个节点；金属化孔只在其落到的多块铺铜同网络时才把它们连起来。这样也不依赖铺铜的绘制顺序。
5. 每个焊盘在对应层采样落点，得到“artwork 物理网络”；覆盖率与偏移按“最近焊盘闪光”衡量，只认闪光（D03），不认路过焊盘的走线，搜索半径取 `max(0.3mm, 0.6 x 焊盘短边)`。

不用精确几何布尔运算的原因：Gerber 的圆弧、区域填充、正负极性叠加用布尔很容易在边界上出错，而这里只需要“连没连”，0.05mm 栅格加连通域在 2 层板上足够快也足够稳。

## 4. 检查项清单

级别含义：`blocker` 表示已能判定板子做出来是错的，必须停机；`error` 表示静态证据明确；`warn` 表示需要人工确认或属于工艺偏差；`info` 表示口径提示，不影响结论。

| 代码 | 级别 | 含义 | 需要的源 |
| --- | --- | --- | --- |
| `S1_S2_TOPOLOGY_MISMATCH` | error / warn | 同名网络的器件端点集合两源不一致；若差异涉及全板位号缺失或多余，降为 warn | S1+S2 |
| `S1_S2_NET_ONLY_IN_ONE_SOURCE` | warn | 该网络只在其中一个来源出现（常见于位号命名差异） | S1+S2 |
| `S1_S2_PIN_MISSING` | warn（默认最多列 10 条） | 引脚级差异：S1 有该引脚，S2 里找不到 | S1+S2 |
| `S1_S2_PIN_EXTRA` | warn（同上） | 引脚级差异：S2 有该引脚，S1 里没有 | S1+S2 |
| `S1_S2_PIN_NOTE` | info | 引脚级差异超过 10 条时的汇总提示 | S1+S2 |
| `IPC_COVERAGE_PARTIAL` | info（覆盖率 ≥90%）/ warn（<90%） | IPC-356 引脚覆盖不满 100%，只对两源都有的引脚做对账，其余不判定 | S2+IPC356 |
| `PAD_COORD_MISMATCH` | error | IPC-356 与 PCB 焊盘坐标差超过 0.05mm | S2+IPC356 |
| `ARTWORK_OPEN` | error | 同一焊盘各层落在多个铜岛，或 S1 同一网络跨多个铜岛 | S3 |
| `ARTWORK_OPEN_SKIPPED` | info | 有网络的引脚未全部进入 artwork 采样（IPC 未覆盖），不对这些网络下开路结论 | S3 |
| `ARTWORK_SHORT` | blocker | 一个铜连通块里出现多个不同网络 | S3 |
| `ARTWORK_PAD_NO_COPPER` | error | 焊盘在对应层没有采样到铜（漏画、整层偏出） | S3 |
| `ARTWORK_PAD_INCOMPLETE` | error | 闪光搜索半径 `max(0.3mm, 0.6 x 焊盘短边)` 内找不到自己的闪光，或覆盖率低于 25% | S3 |
| `ARTWORK_PAD_SMALL` | warn | 闪光面积占 IPC 焊盘的 25% 到 75%，多为阻焊开窗余量导致的口径差 | S3 |
| `ARTWORK_PAD_OFFSET` | warn / error | 铜中心偏移超过 0.15mm 报 warn，超过 0.3mm 升 error | S3 |
| `ARTWORK_PAD_POSITION` | error | Gerber 焊盘闪光位置与 IPC 坐标差超过 0.05mm | S2.5+S3 |
| `ARTWORK_MODEL_LOW_CONFIDENCE` | warn | 建模置信度不足，本轮 artwork 结论整体降级 | S3 |
| `RASTER_RES_COARSENED` | info | 板面积过大，栅格分辨率被自动放粗 | S3 |
| `MULTI_BOARD_PARTIAL` | warn | 多 Board 工程只导出了其中一个 PCB，跳过项目级网表对账 | S1/S2 |
| `CPL_COMPONENT_MISSING` | error | PCB 有器件，贴片坐标缺失（会漏贴） | S4 |
| `CPL_COMPONENT_EXTRA` | warn | 贴片坐标有器件，PCB 位姿里没有 | S4 |
| `CPL_POSITION_MISMATCH` | warn | 贴片坐标与 PCB 位姿差超过 0.1mm（封装原点口径差异） | S4 |
| `CPL_ROTATION_MISMATCH` | error | 贴片旋转角与 PCB 位姿差超过 1.0 度 | S4 |
| `CPL_SIDE_MISMATCH` | error | 贴片文件标的面与 PCB 器件的面不一致 | S4 |
| `BOM_COMPONENT_MISSING` | error | PCB 有器件，BOM 缺失（会漏料） | S4 |
| `BOM_COMPONENT_EXTRA` | warn | BOM 有器件，PCB 位姿里没有 | S4 |
| `STACKUP_COPPER_LAYER_MISMATCH` | warn | 叠层铜层数与 Gerber 铜层数不一致 | S4+Gerber |
| `STACKUP_THICKNESS_SUSPECT` | warn | 叠层总厚不在 0.4mm 到 6.0mm 之间 | S4 |
| `STACKUP_MULTILAYER_ASSUMPTION` | warn | 铜层数超过 2 层：按「通孔连通所有铜层」假设建模，盲孔/埋孔未建模 | S4 + S3 |
| `CPL_REFDES_MISSING` / `CPL_REFDES_EXTRA` | warn | 缺少器件位姿源时的降级口径：只比对位号集合 | S2+CPL |
| `BOM_REFDES_MISSING` | error | 降级口径下 BOM 漏位号 | S2+BOM |
| `BOM_REFDES_EXTRA` | warn | 降级口径下 BOM 多位号 | S2+BOM |
| `SIGNOFF_CRASH` | blocker | 签核流程自身异常，报告保留堆栈，结论为 UNKNOWN | 全部 |

判定“接错”的责任在拓扑等价与 artwork 连通性。引脚级差异（`S1_S2_PIN_*`）只做提示并限量，因为嘉立创EDA 的原理图网表与 PCB 焊盘在多单元符号、电源符号、位号命名上允许不同叫法，需要人工确认。

`ARTWORK_MODEL_LOW_CONFIDENCE` 是“工具知道自己什么时候不该下结论”：铺铜与异形铜在部分板上会让连通性重建系统性失效，这时把 artwork 的 error/blocker 降为 warn 并写明原因，而不是刷一屏假 blocker。门控有四种触发条件：① 一条短路牵连 ≥8 个网络；② 一条短路牵连 3–7 个网络（真实桥接通常只涉及 2 个相邻网络）；③ 冲突网络 ≥3 个且冲突比超过 5%；④ 孔跨网络采样比例超过 30%。只冲突一两个网络时不降级，因为注入的桥连只冲突 1 个网络，那更像真缺陷。

## 5. 实测

### 5.1 样本与规模

样本：CH224K 诱骗模块（嘉立创EDA 专业版真实工程，已随仓库冻结为 `signoff/fixtures/ch224k`）。

| 项 | 数值 |
| --- | --- |
| 网络 | 13 |
| 引脚 | 51 |
| IPC-356 记录 | 102 条（53 个焊盘引脚 + 49 个过孔测试点） |
| 焊盘 | 53 |
| 器件 | 14 |
| BOM 行 | 10 |
| Gerber 文件 | 10 个（top、bottom、top_mask、bottom_mask、top_silk、bottom_silk、top_paste、outline、drill_drawing、document） |
| 钻孔 | 112 个（PTH 61、Via 49、NPTH 2） |
| 栅格 | 821 x 321，分辨率 0.05mm；artwork 连通域 15 块 |
| 采样点 | 102 个（焊盘与过孔测试点都参与 artwork 采样） |

### 5.2 好板基线

| 指标 | 结果 |
| --- | --- |
| 结论 | PASS |
| error / blocker / warn | 0 / 0 / 0 |
| 两源一致性 | S1 与 S2 端点拓扑 0 条差异；S2 与 IPC-356 覆盖率 100%（51/51），网表对账与坐标核对均 0 条差异 |
| 核心签核耗时 | 复跑约 100 到 160ms（优化闪光索引、铺铜批量判定后；此前 205 到 245ms，随机器负载浮动） |
| 完整 CLI 耗时 | 1.45 到 1.85s（含 `board.png`、定位图与一页签核单 PDF；受机器负载影响） |

耗时分解写在 `report.json` 的 `stats` 里（`artwork_ms`、`topology_s1_s2_ms`、`pad_positions_ms` 等）；机器负载会影响绝对耗时，结论与召回在复跑中不变。

### 5.3 缺陷注入基准（40 个真实变异体）

做法：在真实样本的内存对象上做单点“外科手术”，每个变异体只改一处，跑完立刻还原，不写回工程、不碰原始文件；命中定义为「出现了该类型允许的 finding 代码」。

| 缺陷类型 | 变异体数 | 命中 | 召回 |
| --- | --- | --- | --- |
| 层偏移位（layer_shift） | 8 | 8 | 100% |
| 钻孔偏移（drill_shift） | 4 | 4 | 100% |
| 删金属化孔（drill_delete） | 1 | 1 | 100% |
| 桥连短路（short_bridge） | 4 | 4 | 100% |
| 删焊盘闪光（pad_missing） | 4 | 4 | 100% |
| CPL 旋转错误 | 8 | 8 | 100% |
| CPL 翻面 | 2 | 2 | 100% |
| CPL 坐标偏移 | 2 | 2 | 100% |
| BOM 漏料 | 1 | 1 | 100% |
| CPL 漏件 | 1 | 1 | 100% |
| 原理图漏脚 | 1 | 1 | 100% |
| 叠层铜层缺失（stackup_mismatch） | 1 | 1 | 100% |
| IPC-356 覆盖不足（ipc_coverage） | 1 | 1 | 100% |
| 焊盘坐标偏移（pad_coord_shift） | 1 | 1 | 100% |
| 多 Board 工程（multi_board） | 1 | 1 | 100% |
| 合计 | 40 | 40 | 100% |

干净板误报 0 条，变异体单板平均耗时约 100ms，分类型召回均为 100%（15 类缺陷）。

完整明细（每个变异体的期望代码、实际命中、耗时）见 [基准快照](docs/benchmark.md)，可用 `python -m signoff benchmark --out out/benchmark` 复跑生成同名文件。

### 5.4 三块真实工程的结果

同一套流程试跑三块真实工程（都只读制造包，不启动 EDA）：

| 工程 | 规模 | 结论 | 问题分布 |
| --- | --- | --- | --- |
| CH224K 诱骗模块 | 13 网络、51 引脚、53 焊盘、14 器件 | PASS | 0 条 |
| 降压电源板（MP4573/MP20051） | 19 网络、102 引脚、109 焊盘、48 器件 | PASS_WITH_WARNINGS | warn 75、info 2 |
| 多层控制板 | 43 网络、175 引脚、158 焊盘、37 器件 | PASS_WITH_WARNINGS | warn 4、info 1 |

如实说明：三块板都能完成导出并给出判定，但只有 CH224K 做到 0 问题。另外两块是有条件通过：

- MP4573：artwork 与设计侧在 24 个网络上冲突（冲突比 1.26），触发置信度门控，13 条 `ARTWORK_SHORT` 与 11 条 `ARTWORK_OPEN` 全部降为 warn，另加一条 `ARTWORK_MODEL_LOW_CONFIDENCE`；其余是 30 条 `CPL_POSITION_MISMATCH`、5 条 `S1_S2_PIN_EXTRA`、5 条 `S1_S2_PIN_MISSING`、5 条 `S1_S2_NET_ONLY_IN_ONE_SOURCE`、4 条 `S1_S2_TOPOLOGY_MISMATCH`、1 条 `ARTWORK_PAD_OFFSET`、2 条 info。这块板的铺铜写法让连通性模型不适用，工具选择明说不可判，而不是硬判。
- 多层控制板：IPC-356 只覆盖 76.9% 的引脚（113/175），触发 `IPC_COVERAGE_PARTIAL`（warn）并只对交集对账；另有 3 条 `CPL_POSITION_MISMATCH`（LCD1 差 16.5mm、U4 差 26.1mm、U5 差 1.2mm，均为封装原点口径）和 1 条 `ARTWORK_OPEN_SKIPPED`（info）。

### 5.5 真实运行输出示例

注入桥连 `bridge_U3.A7__U3.A6`（两个不同网络的焊盘用 0.25mm 线连起来），报告只有一条 finding：

```text
结论：FAIL   blocker=1
  [blocker] ARTWORK_SHORT              U2.4           @(5.35,3.00) artwork 上 2 个不同网络连成了同一块铜（短路）：DM + DP
```

报告会为这条 blocker 生成一张放大 4 倍的定位图（以问题点为中心取 3mm 窗口；铜按网络重着色：绿=与问题同网络、品红=短路后才连成一体的铜、红/蓝=其它网络的顶层/底层；十字加红圈标出问题点；焊盘中心点按网络着色：绿=同网络、橙=异网络、灰=未知，近处焊盘同时标位号.引脚与网络名），内嵌进 `index.html`：

![注入桥连后的定位图](docs/assets/crop-bridge-U2.4.png)

把 top 层铜整体偏移 0.20mm（模拟导出器层偏：位置问题报 error，占位口径偏 0.2mm 报 warn）：

```text
结论：FAIL   error=53 warn=102
  [error  ] ARTWORK_PAD_POSITION       C1.2           @(8.35,4.78) 焊盘 C1.2 的 Gerber 闪光位置与 IPC 坐标相差 0.201mm（层偏/坐标导错）
  [error  ] ARTWORK_PAD_POSITION       C1.1           @(9.75,4.78) 焊盘 C1.1 的 Gerber 闪光位置与 IPC 坐标相差 0.205mm（层偏/坐标导错）
```

### 5.6 证据图

`board.png` 是给硬件工程师看的定位图：顶层红、底层蓝、双层紫，焊盘有铜画绿圈、缺铜画灰叉、问题画红环。下图为 CH224K 真实工程签核结果（PASS，0 条问题）：

![CH224K 板面证据图](docs/assets/board-ch224k.png)

### 5.7 两个真实导出陷阱

| 陷阱 | 现象 | 本工具的处理 |
| --- | --- | --- |
| 引脚别名 | IPC-356 把 U3 的两个焊盘写成 `U3.T1`/`U3.T2`，`pads.json` 写成 `U3.B1A12`/`U3.A1B12`，其实是同一焊盘 | 按坐标 0.02mm 内对齐，生成别名映射写进包级告警，不报错 |
| 面标记 | IPC-356 的 327 记录 S 字段全写 `S2`（底层），但 `pads.json` `layer=1`（顶层）、CPL 也是 `T` | 认定导出器 S 字段不可作为板面依据，板面一律以 `pads.json` 的 `layer` 为准，并写一条包级告警 |

### 5.8 多层板实测（4 层）

用用户提供的嘉立创EDA 4/6/8 层样例工程实测（工程与制造包不入库，记录见 [多层板实测](docs/evidence/multilayer-boards.md)）：

| 工程 | 规模（网络/引脚/焊盘） | 结论 | 耗时 | 关键发现 |
| --- | --- | --- | --- | --- |
| 4 层小板（线圈测试） | 导出物为空 | PASS_WITH_WARNINGS warn=1 | 1.9s | 工具如实报规模 0 并告警，没有假装通过 |
| 4 层 H616 开发板 | 180 / 731 / 797 | PASS_WITH_WARNINGS info=1 warn=6 | 9.8s | 一条短路牵连 119 个网络，判为平面层建模失效并整体降级 |
| 4 层超级电容点焊机 | 13 / 46 / 154 | FAIL error=1 warn=172 | 8.8s | 源侧拓扑差异 1 条；artwork 冲突比 46% 触发门控降级 |
| 6 层 FPGA 核心板 | 752 引脚级 | PASS_WITH_WARNINGS warn=15 | 8.7s | 多 Board 工程按单 PCB 子集检查；巨型短路门控生效 |
| 8 层 ZU15EG 核心板 | 3813 / 752 网络 | PASS_WITH_WARNINGS info=1 warn=101 | 35s | 一条短路牵连 652 个网络按建模失效降级；按层并行栅格后从 43.8s 降到 35.2s（1.24×），结果与串行一致 |
| 8 层 RK3588 工程（4 Board） | 490 焊盘 / 979 过孔 | PASS_WITH_WARNINGS warn=9 | 3.9s | 多 Board 工程按单 PCB 子集检查，报 `MULTI_BOARD_PARTIAL` 并跳过项目级网表对账 |
| 4 层 RK3588 / H616 开发板 / H3 开发板 | — | 均 PASS_WITH_WARNINGS（warn 61 / 6 / 13） | 7.4s / 7.1s / 6.3s | 巨型短路被门控降级，其余检查照常 |
| 6 层 ZYNQ 核心板 | — | PASS_WITH_WARNINGS warn=14 | 17.8s | 巨型短路（326 网络）门控降级 |

十个样例板（4 层 ×6、6 层 ×2、8 层 ×2）全部完成导出与判定：9 块 PASS_WITH_WARNINGS、1 块 FAIL（超级电容板：源侧拓扑差异 1 条）。

内层参与建模的证据：H616 板 `stats.artwork.layers` 为 `{top: 492, inner1: 332, inner2: 237, bottom: 268}`，
四层各自有连通块计数，金属化孔负责跨层合并。两块 4 层板的证据图：

![H616 4 层板面图](docs/assets/4l-h616-board.png)

![超级电容点焊机 4 层板面图](docs/assets/4l-supercap-board.png)

多层板（含 6 层、8 层）实测与建模细节见证据文档；第二批 6 块真实板回归见 [more-boards](docs/evidence/more-boards.md)；外部真实板的铺铜/CPL 口径实测见 [real-board-pour-cpl](docs/evidence/real-board-pour-cpl.md)。这轮为多层板修的四个问题：闪光查询从线性扫描改成网格索引（45s → 10s）、铺铜点判定加包围盒缓存、
通孔焊盘覆盖率取外层最大值（不再误报漏画）、单条短路牵连 ≥8 个网络时判为建模失效而不是 blocker。

### 5.9 成熟开源板实测（7 个 Board，逐块导出）

用两块在嘉立创开源广场公开发布、已实际制造使用的工程做外部验证，覆盖 **7 个 Board / 7 个 PCB**。
上一版这 7 块板全部判 FAIL，逐条复核后发现主要是口径与一个多 Board 导出 bug；修复后与人工复核逐板一致：

| Board | 修复前 | 修复后 | 人工复核 |
| --- | --- | --- | --- |
| 开源板 B · LCD 板（2 层） | FAIL（19 error） | **PASS** | 结构孔与不贴件按角色排除，可投 |
| 开源板 B · 核心板（4 层） | FAIL（18 error） | **INDETERMINATE** | 源侧通过，物理层待人工确认 |
| 开源板 A · v1.0 主板 | FAIL | **FAIL**（2 error） | 3.3V 与 5V 短接，不能投 |
| 开源板 A · v1.0 语音 | FAIL | **FAIL**（1 error） | GND 分 3 块，LED 孤立 |
| 开源板 A · v1.1 / v1.2 / v1.2.1 | FAIL | **FAIL**（各 1–4 error） | 电源网络与 GND 真不一致 |

修复后每块板剩下的 error 都能对应到人工复核里的真实问题（例如 v1.2.1 的 GND 分成 7 块 = 主 GND + 5 个 LED 阴极 + D2.2），
没有一条是口径误报。完整对比与根因见 [成熟开源板实测（第二轮）](docs/evidence/mature-board-round2.md)。

多 Board 工程必须逐块导出，`collect` 已支持按名称选择：

```bash
# 一次导出工程内全部 PCB（每块一个独立制造包 + collect-all.json 汇总）
python -m signoff collect "<工程.eprj3>" --out out/signoff --all-boards

# 也可以只导出指定的一块（输出目录自动带板名）
python -m signoff collect "<工程.eprj3>" --out out/signoff --pcb "v1.2.1PCB"
```

> 关键修复：`components.json` 原先固定读「第一个 PCB」，多 Board 工程里会把 A 板的器件位姿
> 拿去和 B 板的贴片文件对账，刷出成片假"漏料/多料/贴反"。现在读当前打开的 PCB。

## 6. 目标验收

完整验收表（含判定标准与证据位置）见 [docs/acceptance.md](docs/acceptance.md)。

| 目标 | 判定标准 | 当前实测 | 结论 |
| --- | --- | --- | --- |
| 真实 EDA 工程一键导出制造包，且原工程零改动 | 一条命令产出全部制造文件；导出前后原工程 SHA256 一致 | 三块真实板的 `manifest.json` 中 `warnings` 为空，`original_unchanged` 为真 | 已达成 |
| 三方网表等价可判定，好板零误报 | S1/S2 端点拓扑 0 差异，S2/IPC-356 在覆盖率 100% 下网表 0 差异；好板 0 error / 0 warn | CH224K `结论：PASS  无问题`，0 条 finding | 已达成 |
| 从制造文件反推物理连通性，检出开路与短路 | 桥连、孔偏移、漏孔等注入缺陷全部命中 | `short_bridge` 4/4、`drill_shift` 4/4、`drill_delete` 1/1、`pad_missing` 4/4 | 已达成 |
| 缺陷注入召回不低于 90% | 命中变异体数除以变异体总数 | 40/40，召回 100%，15 种类型分类型均 100% | 已达成 |
| 单板检查小于 2 秒 | 完整 CLI 墙钟时间含 artwork 反推与全部产物 | 1.45 到 1.85s；核心签核约 100 到 160ms（随机器负载浮动） | 已达成 |
| 全新克隆可复现 | 新克隆 + 新 venv + `pip install -r requirements.txt` 后，测试/自检/基准/签核/批量/证据包全部跑通 | 独立临时目录实测通过（89 文件、1.61 MB），记录见 `docs/evidence/fresh-clone-check.md` | 已达成 |
| 至少 3 个可运行测试用例 | 可离线运行、不依赖本机 EDA、有真实样本 | 205 个 unittest 全绿；另有 3 条离线命令与 `demo/` 演示脚本 | 已达成 |
| 不依赖私有化构建 | 只用嘉立创EDA 公开扩展 API | 只用 `pcb_ManufactureData`、`sch_ManufactureData`、`pcb_PrimitivePad`、`pcb_PrimitiveComponent`、`pcb_Layer`、`sys_FileSystem`，不依赖 PCB_Dfm | 已达成 |
| 多板泛化 | 第二块真实板同样完成导出并给出判定，另有 4 层板实测 | 三块 2 层真实板 + 十块多层样例板 + 两块成熟开源板（7 个 Board）均完成导出与判定；多 Board 逐块导出见 §5.9 | 已达成 |
| 多厂商模型接入（加分项） | 至少两家厂商的模型各自决定调用签核工具，对同一制造包得到同结论 | DeepSeek `deepseek-flash` 与豆包 `doubao-seed-2-1-lite-260915` 各一条真实记录，均自选工具并 PASS / 0 条；见 `docs/evidence/` | 已达成 |
| 演示视频 | 录屏展示真实 I/O、异常处理与局限性 | 真实 I/O、异常处理与局限性都可用 `demo/` 脚本离线复现；视频由作者另行录制（录制资料不随仓库提供） | 未达成 |

## 7. 已知限制

1. 只覆盖铜层连通性：top/bottom 铜加金属化孔。不含阻抗、线宽、间距、环宽、阻焊、丝印等规则检查，也不替代嘉立创官方 DRC/ERC。
2. CPL 旋转校验依赖 PCB 器件位姿源（`components.json`）。老制造包缺这个文件时，降级为只比对位号集合，不校验旋转与位置。
3. 插件焊盘的 IPC 尺寸口径与 PCB 焊盘尺寸不完全一致，本版只对坐标与网络负责，不裁决尺寸差异。
4. 栅格分辨率 0.05mm，小于该尺度的细颈、残铜可能落在判定边界；用最近闪光覆盖率补偿，但不保证等效于精确几何运算。
5. 铺铜与异形铜的建模在部分板上不适用（实测 MP4573 冲突比 1.26；十块样例板里 7 块的 artwork 短路结论被门控降级）。命中 `ARTWORK_MODEL_LOW_CONFIDENCE` 时，artwork 结论只作提示，投板判定要人工跟进，不能当作「已通过」；根因排查与下一版方向见 `docs/evidence/multilayer-boards.md` 第 2.1 节。
6. IPC-356 是测试点文件，平面网络上的引脚经常没有测试点（实测多层控制板只覆盖 76.9%）。覆盖率不满 100% 时只对交集对账，未覆盖部分的开路无法由 IPC 侧证明，只能靠 artwork。
7. 目前试跑过 3 块 2 层真实工程（1 块 PASS、2 块 PASS_WITH_WARNINGS）与 10 块多层样例工程（4 层 ×6、6 层 ×2、8 层 ×2；9 块 PASS_WITH_WARNINGS、1 块源侧差异）。样本仍不算多，泛化性有限。
8. 多层板的跨层判定按「通孔连通所有铜层」的假设处理：内层铜已参与连通性建模，但盲孔、埋孔、背钻没有建模；铜层数超过 2 层时会显式报 `STACKUP_MULTILAYER_ASSUMPTION`（warn），若板上有盲埋孔，跨层结论需人工复核。
9. 过孔测试点按位号前缀 `VIA` 识别为采样点，依赖导出器命名习惯；若导出器改用其它位号命名，可能被当成普通引脚参与比对。
10. 角色分类是启发式的：封装名像结构件、或"多焊盘但全部无焊盘号"会被判为结构件并跳过焊盘完整性检查；如果真实电气件恰好长这样，该件的焊盘结论会缺失（报告里 `BOM_SCOPE_EXCLUDED` 与 `device_roles` 可查）。用 `--ignore-refdes` / `--ignore-code` 可以显式排除，排除项一律以 info 记录，不静默少检。
11. `INDETERMINATE` 表示"这次判不了"，需要人工确认后才能投板；它不是通过。用 `tools/board_regression.py` 在带标签的板集上统计误报/漏判，比单块板的结论更有说服力。

## 8. CLI 参数与退出码

```bash
python -m signoff --help
```

| 子命令 | 用途 | 是否需要 EDA CLI |
| --- | --- | --- |
| `collect` | 复制工程副本，逐个调用嘉立创EDA CLI 导出制造文件，写 manifest | 需要 |
| `check` | 对制造包执行签核；目标给工程路径时会先自动 collect | 目标为制造包时不需要 |
| `selftest` | 用内置真实样本离线跑一遍 | 不需要 |
| `benchmark` | 缺陷注入基准，输出召回、误报、耗时 | 不需要 |
| `batch` | 批量签核：递归找出目录下所有制造包，逐块出报告并写汇总表 | 不需要 |
| `board_regression`（tools/） | 在带标签的板集上统计误报率与漏判 | 不需要 |
| `explain` | 查问题代码的中文含义，可只查一个或列全部 | 不需要 |

| 子命令 | 参数 | 说明 |
| --- | --- | --- |
| `collect` | `project` | 工程路径（`.eprj3` 文件，或包含它的工程目录） |
| | `--out` | 输出根目录，默认 `out/signoff` |
| | `--cli` | 嘉立创EDA CLI 路径，默认查 `LCEDA_CLI` 环境变量与 `C:\Program Files\lceda-pro\lceda-pro.exe` |
| | `--no-copy` | 不复制工程副本，直接打开原工程（只读） |
| | `--keep-work` | 保留 `_work` 临时目录（默认保留） |
| `check` | `target` | 工程路径，或已导出的 `package` 目录 |
| | `--out` | 输出目录，默认放在工程导出目录下的 `report/` |
| | `--no-artwork` | 跳过 Gerber 反推连通性，只做源侧对账 |
| | `--resolution` | artwork 栅格分辨率（mm，默认 0.05）；稠密板可用 0.025 复核可疑短路 |

`batch` 与 MCP 的 `signoff_check_package` 同样支持 `resolution`/`resolution_mm` 参数，口径与 `check` 一致。
| | `--limit` | 终端最多显示多少条问题，默认 30 |
| | `--json` | 额外输出 JSON 明细 |
| `--strict` | 严格模式：存在 warn 也返回退出码 2，便于流水线做零告警门禁 |
| `--all-boards` | 多 Board 工程一次导出全部 PCB（每块一个制造包，另写 `collect-all.json`） |
| `--board` / `--pcb` | 多 Board 工程逐块导出（按名称匹配），输出目录带板名，避免同名覆盖 |
| `--ignore-refdes M*` | 按位号 glob 排除（可重复），例如安装孔/测试点；排除项以 `SCOPE_IGNORED`(info) 记录 |
| `--ignore-code CODE` | 按问题代码排除（可重复），例如 `CPL_POSITION_MISMATCH`；排除项同样以 info 记录 |
| `--bundle` | 额外打一个离线证据包 zip：报告产物 + 定位图 + 一页签核单 + 制造包原件 + 带 SHA256 的清单 |
| `selftest` | `--out` | 报告输出目录，默认写在样本目录旁边 |
| `benchmark` | `target` | 制造包目录，默认用内置样本 |
| `batch` | `root` | 包含多个制造包的目录（也接受单个包） |
| | `--out` | 汇总与各块报告的输出根目录，默认 `out/batch` |
| | `--strict` | 严格模式：任一块有 warn 也算失败 |
| `explain` | `code` | 问题代码，例如 `ARTWORK_SHORT`；省略则列出全部 |
| | `--json` | 输出 JSON |
| | `--out` | 输出目录，写 `benchmark.json` 与 `benchmark.md` |
| | `--kinds` | 只跑指定变异类型 |

| 退出码 | 含义 |
| --- | --- |
| 0 | 通过：verdict 为 `PASS` 或 `PASS_WITH_WARNINGS`；`selftest`、`collect` 成功也是 0 |
| 2 | 失败：存在 error 或 blocker，verdict 为 `FAIL`；`benchmark` 在召回低于 80% 或干净板有 error 时也返回 2 |
| **4** | **不可判**：verdict 为 `INDETERMINATE`——没有已证实缺陷，但有检查项这次判不了（平面层建模失效等），需人工确认；与 2 分开，流水线才能区分"板子有问题"和"这次判不了" |
| 3 | 未知：verdict 为 `UNKNOWN`，通常意味着签核流程自身异常，报告里会有 `SIGNOFF_CRASH` 与堆栈 |
| 1 | 工具自身错误：工程不存在、CLI 找不到、导出超时等，当前行为是 Python traceback |

## 9. 制造包与报告产物

`collect` 产出的 `package/` 目录：

| 文件 | 内容 | 用途 | 是否必需 |
| --- | --- | --- | --- |
| `gerber.zip` | 全部 Gerber 层加 Excellon 钻孔 | S3 物理反推 | 必需 |
| `ipc356a.txt` | IPC-D-356A 逐焊盘记录 | S2.5 交叉校验、采样锚点 | 必需 |
| `pads.json` | PCB 焊盘（坐标、层、网络、尺寸、孔径） | S2 | 必需 |
| `sch_netlist.asc` | 原理图网表（PADS 格式） | S1 | 必需 |
| `cpl.csv` | 贴片坐标（UTF-16LE 带 BOM） | S4 | 必需 |
| `bom.csv` | BOM（UTF-16LE 带 BOM） | S4 | 必需 |
| `stackup.json` | 叠层（单位 mil） | S4 工艺核对 | 必需 |
| `components.json` | PCB 器件位姿（坐标、旋转、层、封装） | S4 贴片对账 | 可选，缺失降级 |
| `sch_netlist.json` | 原理图网表原始 JSON | 留档、人工复核 | 可选 |
| `pcb_info.json` | PCB 文档信息（板名、UUID、打开与就绪状态） | 留档、排障 | 可选 |

同一输出目录下另有 `manifest.json`（每个产物的路径、大小、SHA256、各导出步骤耗时、warnings）与 `project/`（工程副本）。

`check` 的报告产物：

| 文件 | 内容 |
| --- | --- |
| `report.json` | 结论、规模统计、逐条 finding（代码、级别、位号、引脚、坐标、消息、证据）、输入文件哈希、耗时分解 |
| `report.md` | 同上，人读版 |
| `index.html` | 单文件报告：verdict 徽标、规模、逐条问题、定位图卡片、输入哈希表 |
| `signoff.pdf` | 一页式签核单（A4）：结论徽标、规模、板面图、问题清单、定位图、输入文件 SHA256，可直接打印归档 |
另外 HTML 报告带「模型与置信度」面板：分辨率、各层连通块、门控原因都摊开展示。

![HTML 报告模型与置信度面板](docs/assets/report-model-panel.png)
| `board.png` | 板面证据图：顶层红、底层蓝、双层紫；焊盘有铜绿圈、缺铜灰叉、问题红环 |
| `crops/` | 每条 blocker/error 的放大定位图：以问题点为中心取 3mm 窗口、按原始栅格 4 倍放大；铜按网络重着色（绿=同网络、品红=短路铜）、焊盘点按同网络/异网络着色并标位号引脚与网络名；`index.html` 内嵌展示 |

要离线归档或发给同事评审，给 `check` 加 `--bundle`：在报告目录生成 `signoff-bundle-<工程>-<时间>.zip`（本机样本约 326 KB），
里面是报告产物、定位图、一页签核单、制造包原件与带 SHA256 的 `manifest.json`，对方不需要本机 EDA 也能看结论、复核输入。

`index.html` 打开后长这样（注入桥连的 FAIL 报告），判定明细下面是逐条问题定位图：

![HTML 报告：判定明细与问题定位图](docs/assets/report-crops.png)

## 10. MCP 服务

`signoff_mcp.py` 提供本机 stdio MCP 服务，服务名 `tapeout-signoff`，让支持 MCP 的宿主（Claude Code、Cursor 等）直接调用投板签核。

```powershell
.venv\Scripts\python.exe signoff_mcp.py --allowed-root "<授权工程根目录>" --out-root "out\mcp"
```

`--allowed-root` 可重复；也可用环境变量 `EDA_MCP_ALLOWED_ROOTS`（JSON 字符串数组）。`--cli` 指定嘉立创EDA CLI。

| 工具 | 作用 | 落盘 |
| --- | --- | --- |
| `signoff_check_package` | 对已导出的制造包做离线签核，可关掉 artwork 反推 | 仅报告，写 `--out-root` |
| `signoff_collect` | 调用嘉立创EDA CLI 导出制造包 | 制造包写 `--out-root`，不写回工程 |
| `signoff_benchmark` | 跑缺陷注入基准，可按变异类型过滤 | 仅报告，写 `--out-root` |
| `signoff_batch` | 递归发现目录下所有制造包，逐块判定并写 `batch-summary.json/markdown` | 仅报告，写 `--out-root` |
| `signoff_explain_codes` | 查 finding 代码的中文含义 | 不落盘 |

边界：读只允许 `--allowed-root` 内的真实路径，写只允许 `--out-root` 内；路径的任一段是符号链接或目录联接一律拒绝；失败返回 `{"ok": false, "error": "中文可操作提示"}`，不把异常抛给宿主。判定逻辑全部复用 CLI 实现，不在 MCP 层复制规则。

```json
{
  "mcpServers": {
    "tapeout-signoff": {
      "command": "C:\\path\\to\\repo\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\repo\\signoff_mcp.py", "--allowed-root", "C:\\path\\to\\approved-boards"]
    }
  }
}
```

### 10.1 协议级调用与宿主接入

`demo/mcp_client_demo.py` 用标准 MCP 客户端（`mcp` 包，stdio + JSON-RPC）拉起服务、列出工具、调一次真实签核。这条演示不依赖任何模型厂商，证明工具侧只依赖 MCP 协议。

`integrations/` 下给了 Claude Desktop、Cursor、VS Code 三份可直接改路径使用的配置，以及共用约定说明：见 [宿主接入](integrations/README.md)。

### 10.2 多厂商模型接入

`demo/multivendor_demo.py` 让大模型自己决定调哪个工具、传什么参数，再根据工具返回汇报。适配器覆盖四类接口：

| `--provider` | 接口形态 | 需要的凭据 |
| --- | --- | --- |
| `deepseek` | OpenAI 兼容 `/chat/completions` | `OPENAI_API_KEY`、`OPENAI_BASE_URL` |
| `openai` | OpenAI 官方或任意兼容网关 | 同上 |
| `doubao` / `kimi` / `glm` / `qwen` | 火山方舟 OpenAI 兼容 `/chat/completions` | `ARK_API_KEY` |
| `anthropic` | Messages API `/v1/messages`（工具调用协议不同，单独适配） | `ANTHROPIC_API_KEY` |

```powershell
python demo\mcp_client_demo.py
python demo\multivendor_demo.py --provider deepseek --model deepseek-flash
python demo\multivendor_demo.py --provider doubao --model doubao-seed-2-1-lite-260915
```

脚本把整段对话写进 `out/demo/multivendor/<provider>-<时间>.md`，内容包括模型名、工具名、入参、工具返回摘要与模型结论，作为「真实调用」的原始记录；脱敏后的原始记录随仓库提交在 `docs/evidence/multivendor/`：

| 记录 | 厂商与模型 | 模型自决行为 |
| --- | --- | --- |
| [deepseek-20261207-231908.md](docs/evidence/multivendor/deepseek-20261207-231908.md) | DeepSeek `deepseek-flash` | 先调 `signoff_check_package`，再主动调 `signoff_explain_codes` 核对问题代码含义，最后说明 PASS 不等于电气设计正确 |
| [doubao-20261207-232105.md](docs/evidence/multivendor/doubao-20261207-232105.md) | 豆包 `doubao-seed-2-1-lite-260915` | 自己选中 `signoff_check_package` 并传 `with_artwork=true`，按返回的 `counts` 汇报 0 问题 |

两家厂商的模型都没有被告知工具名与参数格式，是各自在工具清单里选的；同一套 `signoff/` 判定逻辑与 MCP 服务一行未改。协议级调用记录见 [docs/evidence/mcp-client.txt](docs/evidence/mcp-client.txt)（不依赖任何模型厂商）。

## 11. 与嘉立创EDA 的集成

### 11.1 只用标准导出 API

`signoff/js/` 下的导出脚本只调用嘉立创EDA 专业版的公开扩展 API：`pcb_ManufactureData.getGerberFile`、`getPickAndPlaceFile`、`getBomFile`、`getIpcD356AFile`、`sch_ManufactureData.getNetlistFile`、`pcb_PrimitivePad`、`pcb_PrimitiveComponent`、`pcb_Layer.getStackup`、`sys_FileSystem.saveFileToFileSystem`。全部是本地客户端能力，不调用私有化构建或云端服务，换一台装了专业版的 Windows 机器就能复现。

### 11.2 实测踩坑

| 坑 | 现象 | 正确做法 |
| --- | --- | --- |
| 一次 invoke 一个文件 | 批量导出会 `REQUEST_TIMEOUT`，且结果全丢 | 每个产物一次 invoke，失败只重试这一步 |
| 调 `pcb_*` 前必须切到 PCB 文档 | 当前文档是原理图时会挂到超时 | 先 `openDocument(pcbUuid)` 再 `waitForDocumentReady` |
| 扩展权限 | 不带 `--ext-uuid eda` 时 `saveFileToFileSystem` 被外部交互权限拦 | 调用必须带 `--ext-uuid eda` |
| 导出 API 返回的是 File 对象 | 以为拿到的是路径，写盘落空 | 调 `eda.sys_FileSystem.saveFileToFileSystem(绝对路径, file)` 落盘 |
| 原理图网表 | `sch_Netlist.getNetlist()` 的 nets 是空的 | 用 `sch_ManufactureData.getNetlistFile(name, 'PADS')` 导 PADS 网表 |
| 叠层单位 | 叠层数值看起来像毫米，其实是 mil | 读 `unit` 字段，统一按 mil 乘 0.0254 换算 |
| `--timeout` 到期 | 超时不会中断 JS | 重试前先探活会话，再决定重开还是继续 |
| 单实例锁被残留进程占住 | 上一次导出留下的无窗口 `lceda-pro` 进程会让下一次 `open`/`invoke` 空转到 `REQUEST_TIMEOUT`，看起来像"工程太大" | 导出收尾按 PID 差集结束本次拉起的进程；仍失败时错误信息直接给出残留进程数与关闭命令 |

## 12. 与比赛要求对应

| 比赛要求 | 本仓库对应 |
| --- | --- |
| 独立公开仓库 | 本仓库只包含投板签核工具（`signoff/`、`signoff_mcp.py`、测试、文档、`demo/`），不携带其它产品代码 |
| 提交记录 | 按里程碑分批提交：导出链路、artwork 反推、拓扑比对、缺陷注入基准、文档与演示脚本；每一步都能用命令复现 |
| ≥3 个可运行用例 | 205 个 unittest；另有 `selftest`、`check`、`benchmark` 三条离线命令与 `demo/run_demo.ps1` 演示脚本 |
| 真实 I/O | 三块真实嘉立创EDA 工程导出并判定（结果见第 5 节），内置 CH224K 真实制造包快照供离线复现 |
| 异常处理 | 制造包缺文件 → `SIGNOFF_CRASH`（blocker）+ 退出码 2，报告仍生成；工程路径不存在 → 退出码 1，与「板子不合格」区分 |
| 已知限制 | 第 7 节逐条列出，包括铜层连通性边界、门控降级、IPC 覆盖率不足、多层板盲埋孔未建模 |
| 话题标签 | `#嘉立创EDA AI生态热身赛` `#嘉立创EDA CLI API AI硬件开发工具生态热身赛` |

配套文档：[实测总览（评审速览）](docs/evaluation.md)、[CI 说明](docs/ci.md)、[评审期复跑记录](docs/results.md)、[使用手册](docs/usage.md)、[设计实现](docs/tapeout-signoff.md)、[目标验收表](docs/acceptance.md)、[基准明细](docs/benchmark.md)、[多厂商接入证据](docs/evidence/README.md)、[变更记录](CHANGELOG.md)。

## 13. 许可

[MIT License](LICENSE)。第三方资料、用户手册和图纸不自动获得本项目许可。
