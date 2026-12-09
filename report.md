# 投板签核报告：CH224K（示例：注入桥连）

- 结论：**FAIL**
- 生成时间：2026-12-09T23:44:40+08:00
- 问题统计：阻断 1

## 本次覆盖范围

| 检查面 | 覆盖情况 |
| --- | --- |
| 物理连通性(artwork) | 分辨率 0.05 mm，层数 2 |
| 源侧 S1↔S2 | S1 13 网络 / S2 53 焊盘 |
| IPC-356 覆盖率 | 100.0%（只对交集负责） |

## 放行清单（能不能投）

| 检查项 | 状态 | 说明 |
| --- | --- | --- |
| 没有已证实的缺陷 | 不通过 | blocker=1 error=0 |
| 没有判不了的检查项 | 通过 | 无 |
| 源侧对账已执行 | 通过 | S1 13 网络 / S2 53 焊盘 |
| 物理连通性有结论 | 通过 | 分辨率 0.05mm |
| 证据范围完整 | 通过 | 四源齐全 |
| warn 已分类确认 | 通过 | 无 |
| 综合结论 | 不通过 | FAIL |

## 输入与规模

| 项 | 值 |
|---|---|
| gerber_layers | ["bottom", "bottom_mask", "bottom_silk", "document", "drill_drawing", "outline", "top", "top_mask", "top_paste", "top_silk"] |
| ipc_records | 102 |
| ipc_pins | 53 |
| ipc_vias | 49 |
| region_model | geometry |
| pcb_pads | 53 |
| s1_nets | 13 |
| s1_pins | 51 |
| cpl_placements | 14 |
| bom_lines | 10 |
| topology_s1_s2_ms | 0 |
| compare_s1_s2_ms | 0 |
| ipc_coverage | 1.0 |
| ipc_common_pins | 51 |
| ipc_coverage_ms | 0 |
| pad_coords_ms | 0 |
| two_pin_refs | 10 |
| drill_vs_pads_ms | 0 |
| device_roles | {"electrical": 14} |
| mechanical_refdes | [] |
| artwork_ms | 110 |
| artwork | {"resolution_mm": 0.05, "coarsened": false, "grid": [821, 321], "layers": {"top": 21, "bottom": 5}, "pads": 102, "pads_with_copper": 102, "nodes": 14, "holes": 112, "plated_holes": 110, "holes_conflict": 0, "regions": {"top": 45, "bottom": 9}, "largest_island_share": {"top": 0.817, "bottom": 0.785}} |
| resolution_mm | 0.05 |
| compare_s1_artwork_ms | 0 |
| pad_positions_ms | 0 |
| fine_verify | ran |
| fine_resolution_mm | 0.025 |
| fine_verify_downgraded | 0 |
| fine_verify_ms | 193 |
| artwork_conflict_ratio | 0.0769 |
| artwork_hole_conflict_ratio | 0.0 |
| hole_span_unknown_files | [] |
| board_components | 14 |
| cpl_vs_board_ms | 0 |

## 判定明细

| 级别 | 代码 | 网络 | 位号 | 引脚 | 坐标(mm) | 层 | 说明 | 期望 | 实际 |
|---|---|---|---|---|---|---|---|---|---|
| 阻断 | ARTWORK_SHORT | DM + DP | U2 | 4 | 5.349, 3.000 |  | artwork 上 2 个不同网络连成了同一块铜（短路）：DM + DP | 不同网络必须电气隔离 | 连通域 7 包含 DM(3脚)、DP(3脚) |

## 输入文件（SHA256）

| 文件 | 大小 | SHA256 |
|---|---|---|
| gerber.zip | 174706 | `1a12e9f475ad870ddbc0f7dc6202f9d511789641ef4f171aa47ae0129e525765` |
| ipc356a.txt | 9732 | `9b4647a573f2d7211e96c6394530e83d8a62d52248eb8420cb2679b1ca60be6f` |
| pads.json | 57065 | `28a072aeac904d14e9a2d0a9c107ac6a32abeee6c41afb46575cd9b7e81cf79d` |
| sch_netlist.asc | 1049 | `fa6d15735eaee3bc694dc69790b09a20b421f3dedf81c238ddf9880143d7cd00` |
| cpl.csv | 4960 | `f4f7172201a46599f422d34862393af37fc1ae28ee68ac02ab82431b95c0ddaf` |
| bom.csv | 1450 | `b1582313baea09072c52eec7bee51bbeddc6d7568e3dc23c511822a95956570d` |
| stackup.json | 2672 | `2c7ef94b7214d05cc864b1c24db599ebeb3136e1a145f9750a45671011a109f5` |
| components.json | 32902 | `6c98a36677d01b7c281fb1239a389623015144644b19b250116e92c692117d45` |

## 边界说明

- 本报告校验的是“制造文件与设计源是否一致”，不替代嘉立创官方 DRC/ERC，也不做电气性能签核。
- 栅格连通性分辨率默认 0.05mm；小于该尺度的毛刺/残铜可能落在判定边界，报告中会标注。
- 短路/开路判定基于铜几何与钻孔，不包含阻抗、回流、EMC 等电气结论。
