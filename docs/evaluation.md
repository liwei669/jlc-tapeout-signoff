# 实测总览（评审速览）

一页看完这个工具在三类数据上到底得到了什么，以及边界在哪里。所有数字都可以用本文末尾的命令复现。

## 1. 一句话结论

从嘉立创EDA 专业版工程导出制造包后，工具能把 Gerber/钻孔反推成物理铜连通性，
与原理图网表、PCB 网表、IPC-356、贴片坐标、BOM 做同构比对，**在 40 个单点缺陷上全部命中、
干净板 0 误报**；在 13 块真实工程（3 块 2 层 + 10 块多层样例）上完成导出与判定，
并如实标出"当前轮不对 artwork 下结论"的板子，而不是给出假 PASS。

## 2. 判定能力实测

| 数据 | 数量 | 结果 |
| --- | --- | --- |
| 单点缺陷注入（15 类：桥连、开路、孔偏移、漏孔、缺焊盘、CPL 旋转/偏移/漏贴、BOM 漏料、叠层缺层、IPC 覆盖不足、焊盘坐标错、多 Board 等） | 40 个 | 召回 **40/40 = 100%** |
| 干净板误报 | 1 块冻结真实样本 | **0 条** error/blocker/warn |
| 2 层真实工程 | 3 块 | CH224K PASS；降压电源板 PASS_WITH_WARNINGS（warn 75、info 2，门控降级）；多层控制板 PASS_WITH_WARNINGS（warn 4、info 1） |
| 4 层样例工程 | 6 块 | 5 块 PASS_WITH_WARNINGS、1 块 FAIL（源侧拓扑差异 1 条） |
| 6 层样例工程 | 2 块 | 均 PASS_WITH_WARNINGS（其中 1 块为多 Board 工程，按单 PCB 子集检查） |
| 8 层样例工程 | 2 块 | 均 PASS_WITH_WARNINGS（含一个 4 Board 工程按单 PCB 子集检查） |

## 3. 性能

| 场景 | 耗时 |
| --- | --- |
| 缺陷基准单块（平均） | 约 90–130 ms |
| CH224K 核心签核 | 约 100–160 ms（随负载浮动） |
| 完整 CLI（含报告、定位图、一页 PDF） | 1.45–1.85 s |
| 4 层样例板（100–200mm） | 5.5–8.8 s |
| 6 层样例板 | 8.6–17.8 s |
| 8 层样例板（最大 200mm 见方） | 约 30–43 s（按层并行后） |

大面积/多层板耗时主要花在把几十万个 Gerber 图元逐层画进栅格；已用闪光网格索引、
铺铜批量判定、轮廓包围盒缓存压掉约 4 倍。`check --resolution` 可调栅格做复核。

## 4. 已知边界（都写进报告，不藏在代码里）

| 边界 | 表现 | 当前处理 |
| --- | --- | --- |
| 平面层/铺铜建模 | 多层真实板的 artwork 短路结论多数会被门控降级（报告给出孔跨网络采样比例：H616 板 661/877、ZU15EG 板 4252/6442、样本板 0/110） | 报告明确写"本轮不对 artwork 下结论"，其余检查照常；根因排查见 `docs/evidence/multilayer-boards.md` §2.1 |
| 2 网络短路的真伪 | 部分为栅格取整造成的假短路，部分为平面层几何问题 | 提供 `--resolution` 复核；0.01mm 局部复核结论见证据文档 |
| 盲孔/埋孔 | 导出物拿不到孔的层跨度 | 按"通孔连通所有铜层"建模，并报 `STACKUP_MULTILAYER_ASSUMPTION` |
| 多 Board 工程 | 一次只导出一个 PCB，原理图网表覆盖整个工程 | 报 `MULTI_BOARD_PARTIAL`，跳过项目级对账，结论只覆盖该 PCB |
| 规则检查 | 不做阻抗/线宽/间距 | 明确定位为"连通性签核"，不替代官方 DRC |

## 5. 复现命令

```powershell
# 离线：不装 EDA 也能跑（冻结真实制造包）
python -m signoff selftest
python -m signoff benchmark

# 真实工程：导出 + 签核
python -m signoff collect "<工程.eprj3>" --out out\signoff
python -m signoff check "out\signoff\<工程>-<时间>\package"

# 复核可疑短路：更细栅格
python -m signoff check "<package>" --resolution 0.025
```

## 6. 数据说明

- 2 层真实板的制造包冻结在 `signoff/fixtures/`（脱敏后随仓库提交），任何人都能离线复现；
- 10 块多层样例工程来自公开的嘉立创EDA 样例（核心板/开发板/测试底板），
  工程与制造包**不随仓库提交**，只提交结论、规模、耗时与假设，见 `docs/evidence/multilayer-boards.md`；
- 所有结论都能用 `report.json` 里的输入 SHA256 与 `stats` 交叉核对。
