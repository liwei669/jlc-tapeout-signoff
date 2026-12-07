# 缺陷注入基准快照（2026-12-07，Windows 11 / Python 3.15）

> 本文件由 `python -m signoff benchmark` 生成，用于评审直接查看结果，不需要本机跑；
> 数字随机器与并发负载浮动，复跑请以当次输出为准。

# 缺陷注入基准

- 样本：`signoff/fixtures/ch224k`
- 干净板结论：**PASS**，问题 0 条（error/blocker 0 条），耗时 248 ms
- 变异体：36 个，命中 36 个，**召回率 100.0%**
- 单板平均耗时：191 ms

## 分类型召回

| 类型 | 命中/总数 | 召回 |
|---|---|---|
| bom_drop | 1/1 | 100% |
| cpl_drop | 1/1 | 100% |
| cpl_position | 2/2 | 100% |
| cpl_rotation | 8/8 | 100% |
| cpl_side | 2/2 | 100% |
| drill_delete | 1/1 | 100% |
| drill_shift | 4/4 | 100% |
| layer_shift | 8/8 | 100% |
| netlist_drop | 1/1 | 100% |
| pad_missing | 4/4 | 100% |
| short_bridge | 4/4 | 100% |

## 明细

| 变异体 | 类型 | 命中 | 耗时(ms) | 说明 |
|---|---|---|---|---|
| `layer_shift_top_+0.20_+0.00` | layer_shift | 是 | 206 | top 层铜整体偏移 (+0.20, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.50_+0.00` | layer_shift | 是 | 174 | top 层铜整体偏移 (+0.50, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.00_+0.40` | layer_shift | 是 | 186 | top 层铜整体偏移 (+0.00, +0.40) mm，模拟层偏/对位错误 |
| `layer_shift_top_+0.30_+0.30` | layer_shift | 是 | 181 | top 层铜整体偏移 (+0.30, +0.30) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.20_+0.00` | layer_shift | 是 | 178 | bottom 层铜整体偏移 (+0.20, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.50_+0.00` | layer_shift | 是 | 182 | bottom 层铜整体偏移 (+0.50, +0.00) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.00_+0.40` | layer_shift | 是 | 185 | bottom 层铜整体偏移 (+0.00, +0.40) mm，模拟层偏/对位错误 |
| `layer_shift_bottom_+0.30_+0.30` | layer_shift | 是 | 185 | bottom 层铜整体偏移 (+0.30, +0.30) mm，模拟层偏/对位错误 |
| `drill_shift_+0.40_+0.00` | drill_shift | 是 | 178 | 金属化孔整体偏移 (+0.40, +0.00) mm，模拟钻孔对位错误 |
| `drill_shift_+1.20_+0.00` | drill_shift | 是 | 176 | 金属化孔整体偏移 (+1.20, +0.00) mm，模拟钻孔对位错误 |
| `drill_shift_+0.80_-0.80` | drill_shift | 是 | 181 | 金属化孔整体偏移 (+0.80, -0.80) mm，模拟钻孔对位错误 |
| `drill_shift_+0.00_+1.50` | drill_shift | 是 | 179 | 金属化孔整体偏移 (+0.00, +1.50) mm，模拟钻孔对位错误 |
| `drill_delete_plated` | drill_delete | 是 | 139 | 删掉全部金属化孔，模拟钻孔文件漏孔/漏导出 |
| `bridge_U3.A7__U3.A6` | short_bridge | 是 | 180 | 在 top 层把 U3.A7(DM) 与 U3.A6(DP) 用 0.25mm 线连起来 |
| `bridge_U3.B6__U3.A7` | short_bridge | 是 | 184 | 在 top 层把 U3.B6(DP) 与 U3.A7(DM) 用 0.25mm 线连起来 |
| `bridge_U3.A6__U3.B7` | short_bridge | 是 | 190 | 在 top 层把 U3.A6(DP) 与 U3.B7(DM) 用 0.25mm 线连起来 |
| `bridge_U3.B7__U3.A5` | short_bridge | 是 | 175 | 在 top 层把 U3.B7(DM) 与 U3.A5(CC1) 用 0.25mm 线连起来 |
| `pad_flash_missing_C1.2` | pad_missing | 是 | 187 | 删掉 C1.2 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_LED1.1` | pad_missing | 是 | 184 | 删掉 LED1.1 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_R1.1` | pad_missing | 是 | 184 | 删掉 R1.1 在 top 层的焊盘闪光，模拟漏焊盘 |
| `pad_flash_missing_R2.2` | pad_missing | 是 | 184 | 删掉 R2.2 在 top 层的焊盘闪光，模拟漏焊盘 |
| `cpl_rotate_C1_+180` | cpl_rotation | 是 | 186 | 把 C1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_C1_+90` | cpl_rotation | 是 | 190 | 把 C1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_LED1_+180` | cpl_rotation | 是 | 180 | 把 LED1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_LED1_+90` | cpl_rotation | 是 | 186 | 把 LED1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_R1_+180` | cpl_rotation | 是 | 196 | 把 R1 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_R1_+90` | cpl_rotation | 是 | 210 | 把 R1 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_rotate_R2_+180` | cpl_rotation | 是 | 213 | 把 R2 的贴片旋转角改 +180°，模拟 CPL 转错 |
| `cpl_rotate_R2_+90` | cpl_rotation | 是 | 208 | 把 R2 的贴片旋转角改 +90°，模拟 CPL 转错 |
| `cpl_side_C1` | cpl_side | 是 | 235 | 把 C1 的贴片板面从 top 改成 B，模拟贴错面 |
| `cpl_side_LED1` | cpl_side | 是 | 205 | 把 LED1 的贴片板面从 top 改成 B，模拟贴错面 |
| `cpl_shift_R1_+0.30_+0.00` | cpl_position | 是 | 211 | 把 R1 的贴片坐标平移 (+0.30, +0.00) mm，模拟坐标导错 |
| `cpl_shift_R2_+0.30_+0.00` | cpl_position | 是 | 278 | 把 R2 的贴片坐标平移 (+0.30, +0.00) mm，模拟坐标导错 |
| `bom_drop_line` | bom_drop | 是 | 241 | 删掉 BOM 一行（R2,R3,R4,R5,R6），模拟 BOM 漏料 |
| `cpl_drop_R6` | cpl_drop | 是 | 184 | 删掉贴片坐标里 R6 一行，模拟 CPL 漏件 |
| `s1_drop_pin_C1.2` | netlist_drop | 是 | 172 | 从原理图网表 VDD 里删掉引脚 C1.2，模拟改版后网表不同步 |
