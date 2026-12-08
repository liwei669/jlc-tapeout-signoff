# 投板签核 5 分钟演示脚本

目标：在 5 分钟内让评委看到“真实输入、真实判断、真实输出、异常处理、局限性”五件事，不靠 PPT 讲概念。

第一次用先看 [使用手册](usage.md)；现场照着念的版本见 [录屏提词卡](record-card.md)；录前预跑用 `powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1`（传 `-Project` 会顺手真实导出并打印录制要用的命令）。

## 录制前准备

1. 机器上装好嘉立创 EDA 专业版，确认 `C:\Program Files\lceda-pro\lceda-pro.exe` 存在；或在终端先 `set LCEDA_CLI=<实际路径>`。
2. 仓库根目录打开 PowerShell，激活虚拟环境：`.\.venv\Scripts\Activate.ps1`，`python -m signoff --version` 能返回版本号。
3. 准备好一块真实工程（本次用 CH224K 诱骗模块）。**提前跑一次** `collect`，因为首次打开专业版要 10 秒以上，现场第一次跑会显得很慢；正式录制时用第二次运行。
4. 把录屏窗口里的私人路径处理掉：工程放在本地任意目录即可，录制时终端提示符切到仓库根目录，路径里不要带用户名或桌面目录名。
5. 预先打开一个文本编辑器窗口放 `report.md`，浏览器窗口放 `index.html`，图片查看器放 `board.png`，切换时不用等加载。
6. 屏幕分辨率 1920x1080，终端字号调到录制后能看清 13px 等效；终端宽度至少 120 列，避免输出折行。
7. 想拍多厂商镜头的话，提前在 `.env` 里放好对应厂商的 key；没有 key 就只拍 `demo\mcp_client_demo.py` 的协议级演示。

## 分镜

| 时间 | 画面操作 | 旁白要点 | 要展示的真实输出 |
| --- | --- | --- | --- |
| 0:00 – 0:25 | 停在仓库根目录，光标在终端 | 投板签核要回答的不是“设计合不合规”，而是“板厂照这包文件做出来，是不是图纸那个东西”。DRC 和 IPC-356 都在 EDA 里面，导出器错了它们一起错。 | 终端只显示 `python -m signoff --help` 的子命令列表 |
| 0:25 – 1:35 | 粘贴 `collect` 命令回车，切到 EDA 窗口让它自己跑，再切回终端 | 一条命令完成导出：先复制工程副本，再用官方扩展 API 逐个导出，每个产物一次调用，失败只重试这一步；全程不写原工程，前后各做一次哈希快照。 | `{"step": "open", "ms": ...}`、`{"step": "gerber", "ms": 3386, "size": 174703}` 等步骤行；结尾 `warnings: []`、`original_unchanged: True`、`制造包：...\package`、`清单：...\manifest.json` |
| 1:35 – 2:25 | 粘贴 `check` 命令；打开 `report.md`、`board.png` 与一页签核单 `signoff.pdf` | 好板必须干净。三方网表按“器件端点拓扑”判等：两极元件不看脚号，名字不同也不算差异；这时 verdict 是 PASS，0 error、0 warning。证据图里绿圈是“焊盘上有铜”，红环标问题，这张图是给硬件工程师看的。 | `工程：...` `结论：PASS  无问题` `json/md/html/png` 四个产物路径 |
| 2:25 – 3:30 | 粘贴 `python demo\mutants_demo.py`，终端滚过 4 个变异体 | 现在把四类典型制造缺陷注进内存里的图元：桥连、整层偏 0.2mm、漏一个焊盘闪光、CPL 转 180 度。不改工程、不改制造包，每个变异体跑完立刻还原，命中判定是“出现该类型允许的代码”，不是“随便报一条”。 | 桥连：`结论：FAIL   blocker=1` + 一条 `[blocker] ARTWORK_SHORT U2.4 @(5.35,3.00) ... DM + DP`；层偏：`结论：FAIL   error=53 warn=102` + `[error] ARTWORK_PAD_POSITION C1.2 @(8.35,4.78) ... 0.201mm`；漏焊盘：`结论：FAIL   error=2`（`ARTWORK_PAD_INCOMPLETE` + `ARTWORK_PAD_POSITION 1.401mm`）；CPL 转错：`结论：FAIL   error=1`（`CPL_ROTATION_MISMATCH 180.0°`） |
| 3:30 – 4:05 | 粘贴 `benchmark` 命令 | 单个例子不算证据，所以有缺陷注入基准：40 个单点变异体，覆盖层偏、孔偏、漏孔、桥连、漏焊盘、CPL 转错、翻面、坐标偏、BOM 漏料、CPL 漏件、原理图漏脚。命中定义是“出现该类型允许的代码”，不是“随便报一条”。 | `干净板：PASS  问题 0 条  error/blocker 0 条`、`变异体：40  命中 40  召回 100.0%`、15 行分类型表（耗时随机器负载浮动，约 100–150 ms，现场以屏幕数字为准） |
| 4:05 – 4:35 | 换一块板：粘贴 `check "out\signoff\多层控制板-<时间>\package"` | 同一套命令对另一块真实板给出判定：它有 43 个网络、158 个焊盘，结果是 PASS_WITH_WARNINGS。这里要讲清两点：一是它的 IPC-356 只覆盖 76.9% 的引脚，工具只对交集负责并把这件事写进报告；二是 3 条 CPL 坐标差是封装原点口径差，按 warn 提示而不是判错。 | `结论：PASS_WITH_WARNINGS  info=1 warn=4`，`[warn] IPC_COVERAGE_PARTIAL ... 76.9%`、`[warn] CPL_POSITION_MISMATCH LCD1 ... 16.510mm` |
| 4:35 – 4:50 | 切到 `benchmark.md` 明细表，再切回 `index.html` 和 `board.png` | 每条变异体都有名字、期望代码、实际命中、耗时。HTML 报告给结论、规模、逐条问题、输入文件哈希，还有「模型与置信度」面板（分辨率、各层连通块、G36 区域数、最大铜岛占比、孔跨网络采样、门控原因）；PNG 给板面定位。两个真实陷阱也写在报告里：IPC-356 把同一焊盘写成不同引脚名、S 字段把顶层板写成底层——这类差异按坐标和 PCB 数据归一，只作证据，不当错误。 | `benchmark.md` 明细行（如 `layer_shift_top_+0.20_+0.00`、`bridge_U3.A7__U3.A6`、`cpl_rotate_C1_+180`）；`index.html` 的 verdict 徽标与输入哈希表 |
| 4:50 – 5:00 | 停住不动，念限制 | 它只看铜层连通性，不做阻抗、线宽、间距规则；旋转校验需要 `components.json`；0.05mm 栅格会漏更细的颈；铺铜/平面层建模在有的板上不适用，命中门控时它只给提示、不下结论；三块 2 层真实板加十块多层样例板（4/6/8 层）都跑过，样例板是 9 块有条件通过、1 块源侧差异。演示视频之外的结论都不算数。 | 报告底部的边界说明 |

## 异常处理镜头（插在 2:25 之后约 25 秒）

| 场景 | 操作 | 真实输出 | 旁白 |
| --- | --- | --- | --- |
| 制造包缺文件 + 工程路径不存在 | `python demo\abnormal_demo.py`（脚本自动造一个缺 `bom.csv` 的包，再对一个不存在的工程路径执行 `collect`） | 场景一：`结论：FAIL  blocker=1`、`[blocker] SIGNOFF_CRASH 签核流程异常：制造包缺少 bom.csv：...`、报告照常生成、退出码 2；场景二：`signoff.collect.CollectError: 工程不存在：...`、退出码 1 | 缺文件时不猜、不跳过，直接判“没签核成功”并留下原因；退出码分开是为了让流水线区分“板子不合格（2）”和“工具坏了（1）” |

## 多厂商接入实拍（可选镜头，不计入 5 分钟；对应 README 第 10 节 MCP 服务）

- 协议级演示，不依赖任何厂商：`python demo\mcp_client_demo.py`。它用标准 MCP 客户端拉起 `signoff_mcp.py`，列出 5 个工具并真实跑一次 `signoff_check_package`，实测返回 `PASS`、blocker/error/warn/info 全 0。宿主换成 Claude Desktop、Cursor 或自研 agent，工具侧不改一行。
- 真实模型演示（两家厂商各一条，均已入库）：
  - DeepSeek：`python demo\multivendor_demo.py --provider deepseek --model deepseek-flash`
  - 豆包（火山方舟）：`python demo\multivendor_demo.py --provider doubao --model doubao-seed-2-1-lite-260915`

  模型自己决定调哪个工具、传什么参数，脚本把模型名、工具名、入参、返回摘要写进 `out/demo/multivendor/<provider>-<时间>.md`；脱敏后的记录已提交在 `docs/evidence/multivendor/`，现场可直接打开给评审看，不必重跑。
- 记录里能看到的自决行为：DeepSeek 先调 `signoff_check_package`，又主动调 `signoff_explain_codes` 核对问题代码含义，最后提醒「PASS 不等于电气设计正确」；豆包自己选中 `signoff_check_package` 并传 `with_artwork=true`，按返回的 `counts` 汇报 0 问题。两家模型都没有被告知工具名与参数格式。
- 适配器支持 `deepseek`、`openai`、`doubao`/`kimi`/`glm`/`qwen`（火山方舟兼容端点）、`anthropic`：OpenAI 兼容的走 `/chat/completions`，Anthropic 走 Messages API 的工具调用协议，单独适配。换厂商只换适配器与 key，`signoff/` 与 `signoff_mcp.py` 不改。
- 技术结论：工具是 MCP 服务，模型只负责调度与解释。判定结果由制造包决定，与模型厂商无关——同一个包换模型必须得到同一结论；适配器差异只在 HTTP 请求格式，不在判定逻辑。

## 备用方案

- 在线示例报告可以随时救场：https://liwei669.github.io/jlc-tapeout-signoff/ （注入桥连后的真实 FAIL 报告，纯静态页面，不需要本机环境）。现场 EDA 或网络出问题时，直接打开它讲结论与定位图。


- 现场 EDA 导出失败或超时：直接讲“导出是外部依赖，会超时”，然后跑 `python -m signoff selftest`，用仓库内置的同一块板的制造包快照完成后面全部镜头。离线复现正是这个模块的设计目标之一。
- `benchmark` 在本机并发负载下会变慢：如实说“刚才 100ms 上下，复跑会随负载浮动”，不要改数字，也不要念文档里的固定值。
- 换板镜头若某块板的目录名太长，先用 `Get-ChildItem out\signoff` 看清实际目录名，再复制粘贴，不要现场手打中文路径。
- 多厂商镜头没有可用 key 或模型接口超时：只拍 `python demo\mcp_client_demo.py`，说明协议级调用已跑通，模型侧只需换适配器，不要演接口报错。

## 录制禁忌

- 不说“工业级”“零缺陷”“完全替代 DRC”这类结论；报告里的 PASS 只是“这一包制造文件与设计意图一致”。
- 不展示真实设计机密（网表全文、完整 BOM 值）、不展示 `.env`、不展示私人目录。
- 不剪辑掉失败与降级镜头；异常处理是评分点。
- 视频简介带上 `#嘉立创EDA AI生态热身赛`。

## 附录 A：单缺陷注入演示（`demo\mutants_demo.py`）

在仓库根目录运行 `python demo\mutants_demo.py`。脚本对内置制造包做 4 个单点变异，只在内存里改图元，跑完立刻 `undo()`，全程不写回制造包与工程：

| 变异体 | 实测结论 | 命中代码 |
| --- | --- | --- |
| 桥连 `bridge_U3.A7__U3.A6` | `FAIL   blocker=1` | `ARTWORK_SHORT`（单条，U2.4 的 DM + DP） |
| 层偏 `layer_shift_top_+0.20_+0.00` | `FAIL   error=53 warn=102` | `ARTWORK_PAD_POSITION`（53 条 error）+ `ARTWORK_PAD_OFFSET`（102 条 warn） |
| 漏焊盘 `pad_flash_missing_C1.2` | `FAIL   error=2` | `ARTWORK_PAD_INCOMPLETE`（覆盖率 0%）+ `ARTWORK_PAD_POSITION`（1.401mm） |
| CPL 转错 `cpl_rotate_C1_+180` | `FAIL   error=1` | `CPL_ROTATION_MISMATCH`（相差 180.0°） |

脚本只跑这 4 个，用来在镜头里逐个讲；全量 40 个由 `python -m signoff benchmark` 跑。

## 附录 B：镜头核对清单

| 检查项 | 是否出现 |
| --- | --- |
| 真实工程路径与真实导出（不是合成数据） | 0:25 – 1:35 |
| 一条命令从工程到制造包 | 0:25 – 1:35 |
| 原工程零改动（哈希） | 0:25 – 1:35 |
| 好板 PASS 且 0 问题 | 1:35 – 2:25 |
| 四类单点变异（桥连 blocker、层偏 53 error + 102 warn、漏焊盘、CPL 转错） | 2:25 – 3:30 |
| 召回数字与分类型表 | 3:30 – 4:05 |
| 换一块真实板给出判定（PASS_WITH_WARNINGS、IPC 覆盖不足） | 4:05 – 4:35 |
| 报告 HTML（含模型与置信度面板）与板面 PNG | 4:35 – 4:50 |
| 异常处理（缺文件退出码 2、路径错退出码 1） | 2:25 之后插播 |
| 模型与置信度面板（分辨率、连通块、孔跨网络采样、门控原因） | 4:35 – 4:50 |
| 局限性口播（含门控“不下结论”） | 4:50 – 5:00 |
| 多厂商接入（协议级跑通；有 key 则补模型实拍） | 可选镜头 |