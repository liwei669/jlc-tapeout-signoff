# 投板签核报告：ch224k

- 结论：**PASS**
- 生成时间：2026-12-08T15:48:07+08:00
- 问题统计：无

## 输入与规模

| 项 | 值 |
|---|---|
| gerber_layers | ["bottom", "bottom_mask", "bottom_silk", "document", "drill_drawing", "outline", "top", "top_mask", "top_paste", "top_silk"] |
| ipc_records | 102 |
| ipc_pins | 53 |
| ipc_vias | 49 |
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
| artwork_ms | 167 |
| artwork | {"resolution_mm": 0.05, "coarsened": false, "grid": [821, 321], "layers": {"top": 67, "bottom": 46}, "pads": 102, "pads_with_copper": 102, "nodes": 15, "holes": 112, "plated_holes": 110, "holes_conflict": 0, "regions": {"top": 45, "bottom": 9}, "largest_island_share": {"top": 0.191, "bottom": 0.365}} |
| resolution_mm | 0.05 |
| compare_s1_artwork_ms | 0 |
| pad_positions_ms | 1 |
| artwork_conflict_ratio | 0.0 |
| artwork_hole_conflict_ratio | 0.0 |
| board_components | 14 |
| cpl_vs_board_ms | 0 |

## 判定明细

没有发现问题。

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
