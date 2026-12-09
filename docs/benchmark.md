# 缺陷注入基准

- 样本：`signoff/fixtures/ch224k`
- 干净板结论：**PASS**，问题 0 条（error/blocker 0 条），耗时 124 ms
- 变异体：43 个，命中 43 个，**召回率 100.0%**
- 单板平均耗时：184 ms
- 召回按期望代码命中计；不可判、警告与缺陷结论分别统计，不能把代码命中率当作全部缺陷已证实。
- 验收：通过；结论分布：{'PASS': 2, 'PASS_WITH_WARNINGS': 6, 'INDETERMINATE': 2, 'FAIL': 33, 'UNKNOWN': 0}

## 分类型召回

| 类型 | 命中/总数 | 召回 |
|---|---|---|
| bom_drop | 1/1 | 100% |
| coordinate_scale | 1/1 | 100% |
| cpl_drop | 1/1 | 100% |
| cpl_position | 2/2 | 100% |
| cpl_rotation | 8/8 | 100% |
| cpl_side | 2/2 | 100% |
| drill_delete | 1/1 | 100% |
| drill_shift | 4/4 | 100% |
| ipc_coverage | 1/1 | 100% |
| layer_shift | 8/8 | 100% |
| multi_board | 1/1 | 100% |
| multi_board_mechanical | 1/1 | 100% |
| netlist_drop | 1/1 | 100% |
| pad_coord_shift | 1/1 | 100% |
| pad_missing | 4/4 | 100% |
| region_pad | 1/1 | 100% |
| short_bridge | 4/4 | 100% |
| stackup_mismatch | 1/1 | 100% |

## 明细

| 变异体 | 类型 | 命中 | 耗时(ms) | 说明 |
|---|---|---|---|---|
| `layer_shift_top_+0.20_+0.00` | layer_shift | 是 | 97 | top 层铜整体偏移 (+0.20, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.50_+0.00` | layer_shift | 是 | 302 | top 层铜整体偏移 (+0.50, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.00_+0.40` | layer_shift | 是 | 363 | top 层铜整体偏移 (+0.00, +0.40) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.30_+0.30` | layer_shift | 是 | 367 | top 层铜整体偏移 (+0.30, +0.30) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.20_+0.00` | layer_shift | 是 | 99 | bottom 层铜整体偏移 (+0.20, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.50_+0.00` | layer_shift | 是 | 322 | bottom 层铜整体偏移 (+0.50, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.00_+0.40` | layer_shift | 是 | 312 | bottom 层铜整体偏移 (+0.00, +0.40) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.30_+0.30` | layer_shift | 是 | 305 | bottom 层铜整体偏移 (+0.30, +0.30) mm，模拟层偏/对位错误 |
| `drill_shift_+0.40_+0.00` | drill_shift | 是 | 301 | 金属化孔整体偏移 (+0.40, +0.00) mm，模拟钻孔对位错误 |
| `drill_shift_+1.20_+0.00` | drill_shift | 是 | 323 | 金属化孔整体偏移 (+1.20, +0.00) mm，模拟钻孔对位错误 |
| `drill_shift_+0.80_-0.80` | drill_shift | 是 | 318 | 金属化孔整体偏移 (+0.80, -0.80) mm，模拟钻孔对位错误 |
| `drill_shift_+0.00_+1.50` | drill_shift | 是 | 329 | 金属化孔整体偏移 (+0.00, +1.50) mm，模拟钻孔对位错误 |
| `drill_delete_plated` | drill_delete | 是 | 287 | 删掉全部金属化孔，模拟钻孔文件漏孔/漏导出 |
| `bridge_U3.A7__U3.A6` | short_bridge | 是 | 293 | 在 top 层把 U3.A7(DM) 与 U3.A6(DP) 用 0.25mm 线连起来 |
| `bridge_U3.B6__U3.A7` | short_bridge | 是 | 293 | 在 top 层把 U3.B6(DP) 与 U3.A7(DM) 用 0.25mm 线连起来 |
| `bridge_U3.A6__U3.B7` | short_bridge | 是 | 317 | 在 top 层把 U3.A6(DP) 与 U3.B7(DM) 用 0.25mm 线连起来 |
| `bridge_U3.B7__U3.A5` | short_bridge | 是 | 311 | 在 top 层把 U3.B7(DM) 与 U3.A5(CC1) 用 0.25mm 线连起来 |
| `pad_flash_missing_C1.2` | pad_missing | 是 | 97 | 删掉 C1.2 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_LED1.1` | pad_missing | 是 | 97 | 删掉 LED1.1 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_R1.1` | pad_missing | 是 | 101 | 删掉 R1.1 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_R2.2` | pad_missing | 是 | 122 | 删掉 R2.2 在 top 层的焊盘闪光，模拟漏焊盘 |
| `cpl_rotate_LED1_+180` | cpl_rotation | 是 | 105 | 把 LED1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_SW1_+180` | cpl_rotation | 是 | 95 | 把 SW1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_U1_+180` | cpl_rotation | 是 | 95 | 把 U1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_U2_+180` | cpl_rotation | 是 | 96 | 把 U2 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_LED1_+90` | cpl_rotation | 是 | 98 | 把 LED1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_SW1_+90` | cpl_rotation | 是 | 99 | 把 SW1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_U1_+90` | cpl_rotation | 是 | 94 | 把 U1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_U2_+90` | cpl_rotation | 是 | 95 | 把 U2 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_side_C1` | cpl_side | 是 | 110 | 把 C1 的贴片板面从 top 改成 B，模拟贴错面 |
| `cpl_side_LED1` | cpl_side | 是 | 98 | 把 LED1 的贴片板面从 top 改成 B，模拟贴错面 |
| `cpl_shift_R1_+0.30_+0.00` | cpl_position | 是 | 95 | 把 R1 的贴片坐标平移 (+0.30, +0.00) mm，模拟坐标导错 |
| `cpl_shift_R2_+0.30_+0.00` | cpl_position | 是 | 98 | 把 R2 的贴片坐标平移 (+0.30, +0.00) mm，模拟坐标导错 |
| `bom_drop_line` | bom_drop | 是 | 107 | 删掉 BOM 一行（R2,R3,R4,R5,R6），模拟 BOM 漏料 |
| `cpl_drop_R6` | cpl_drop | 是 | 115 | 删掉贴片坐标里 R6 一行，模拟 CPL 漏件 |
| `stackup_copper_layer_drop` | stackup_mismatch | 是 | 102 | 叠层里删掉一层铜，模拟叠层配置与 Gerber 不一致 |
| `ipc_coverage_drop` | ipc_coverage | 是 | 100 | 删掉约 1/7 的 IPC-356 焊盘记录，模拟测试点文件覆盖不全 |
| `pad_coord_shift_+0.30` | pad_coord_shift | 是 | 100 | 只把 PCB 侧一个焊盘坐标挪 0.3mm，模拟焊盘坐标导出错 |
| `multi_board_marker` | multi_board | 是 | 94 | 把单板制造包标记为多 Board 工程，模拟一次只导出一个 PCB 的场景 |
| `s1_drop_pin_C1.2` | netlist_drop | 是 | 93 | 从原理图网表 VDD 里删掉引脚 C1.2，模拟改版后网表不同步 |
| `region_drawn_hole_pad` | region_pad | 是 | 108 | 把焊盘改成区域绘制 + 带孔多边形（RA6E2 U1.2 形状），应只报区域绘制提示、不报缺铜 |
| `coordinate_scale_x2.54` | coordinate_scale | 是 | 472 | PCB 焊盘坐标整体缩放 ×2.54，模拟 IPC 与 pads.json 单位口径不一致 |
| `multi_board_no_refdes_pads` | multi_board_mechanical | 是 | 94 | 多 Board 工程 + 本板无带位号焊盘（机械板），应登记不适用而不是崩溃 |
