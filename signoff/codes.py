"""投板签核问题代码的解释表。

CLI 的 `python -m signoff explain` 与 MCP 的 `signoff_explain_codes` 共用这一份数据，
避免两处文案漂移。code 是稳定契约，文档可以改，code 不改。
"""
from __future__ import annotations


SEVERITY_LABELS: dict[str, str] = {
    "blocker": "阻断",
    "error": "错误",
    "warn": "警告",
    "info": "提示"
}

VERDICT_LABELS: dict[str, str] = {
    "PASS": "通过：没有 blocking/error/warn 级问题",
    "PASS_WITH_WARNINGS": "有条件通过：只有警告，需人工确认",
    "INDETERMINATE": "不可判：没有已证实的缺陷，但有检查项这次判不了（例如平面层建模失效），"
    "需人工确认后才能投板；它不等于通过，也不等于失败",
    "FAIL": "不通过：存在 error 或 blocker，不能直接投板",
    "UNKNOWN": "结论未知：签核流程自身异常，结果不可用"
}

SIGNOFF_CODES: dict[str, dict[str, str]] = {
    "S1_S2_PIN_MISSING": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "原理图（S1）里有这个引脚，PCB 焊盘数据（S2）里找不到，原理图与 PCB 不同步。",
        "hint": "确认原理图与 PCB 是同一版；核对器件符号引脚号与 PCB 封装焊盘号。"
    },
    "S1_S2_PIN_EXTRA": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "PCB 焊盘数据（S2）里有这个引脚，原理图网表（S1）里没有。",
        "hint": "确认该焊盘是否被误当成器件引脚（测试点/定位孔），或 PCB 改版后原理图未同步。"
    },
    "PAD_COORD_SCALE_MISMATCH": {
        "category": "焊盘与坐标",
        "severity": "warn",
        "meaning": "IPC-356 与 PCB 焊盘坐标整体相差同一个比例（如 ×2.54），通常是两套导出单位"
        "（mil / mm / 0.001in / 0.0001in）口径不一致，而不是每个焊盘各自跑偏。",
        "hint": "核对两套导出的坐标单位后重导；不要按逐脚差异改封装。"
    },
    "MULTI_BOARD_NO_REFDES_PADS": {
        "category": "服务",
        "severity": "info",
        "meaning": "多 Board 工程里本 PCB 没有任何带位号的焊盘（机械板/结构板），"
        "S1↔S2 源侧对账不适用，其余检查照常执行。",
        "hint": "这类板按结构件签核即可，不需要重编号或补网表。"
    },
    "PAD_COORD_ANCHOR_SHIFT": {
        "category": "焊盘与坐标",
        "severity": "warn",
        "meaning": "同一器件的全部焊盘在 IPC-356 与 PCB 数据里整体相差同一个向量，"
        "更像两套导出用了不同的封装原点/锚点，而不是每个焊盘各自跑偏。",
        "hint": "确认封装原点设置后重新导出 IPC-356 与 pads.json；不要按逐脚差异逐个改封装。"
    },
    "PAD_COORD_BOARD_OFFSET": {
        "category": "焊盘与坐标",
        "severity": "warn",
        "meaning": "大量焊盘在 IPC-356 与 PCB 数据里整体相差同一个向量，通常是拼板/坐标系基准不同。",
        "hint": "核对两套导出用的是板坐标还是拼板坐标，统一基准后重导。"
    },
    "CPL_BOARD_OFFSET": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "贴片坐标相对 PCB 器件位姿整体平移同一个向量（常见于拼板/板框原点不同），"
        "不是逐个器件贴错。",
        "hint": "确认 CPL 用的是单板原点还是拼板原点，按单板原点重导即可。"
    },
    "ARTWORK_PAD_REGION_DRAWN": {
        "category": "artwork 物理连通",
        "severity": "info",
        "meaning": "这些焊盘用区域轮廓绘制（没有独立闪光），覆盖率按铜像素计算，"
        "不参与闪光位置/偏移判定；需要人工确认铜环完整。",
        "hint": "在 Gerber 查看器确认这些焊盘的铜环/孔位；如需逐焊盘核位置，用 3D 或 CAM 工具核对。"
    },
    "MULTI_BOARD_CROSS_NET": {
        "category": "服务",
        "severity": "info",
        "meaning": "多 Board 工程里跨到其它 Board 的网络，本包只有其中一个 PCB，这些网络的"
        "S1↔S2 结论本次不判定。",
        "hint": "把其它 Board 的 PCB 也导出并分别签核，或提供包含全部 PCB 的工程。"
    },
    "PAD_COORD_MISMATCH": {
        "category": "焊盘与坐标",
        "severity": "error",
        "meaning": "同一焊盘在 IPC-356 与 PCB 数据中的坐标相差超过 0.05mm，导出链路坐标不一致。",
        "hint": "检查封装原点、坐标单位（mil 与 mm 混用最常见）和导出器版本。"
    },
    "ARTWORK_POUR_CONNECTED": {
        "category": "artwork 物理连通",
        "severity": "warn",
        "meaning": "纯铜图元模型里网络分成多块，但这些焊盘四周被同一块铺铜包围（直连/花焊盘），属铺铜未进模型的建模边界。",
        "hint": "在 EDA 里核对铺铜连通性与网络归属；若铺铜确实是同一块铜，则不是开路。"
    },
    "CPL_ROTATION_SYMMETRIC": {
        "category": "贴片（CPL）",
        "severity": "info",
        "meaning": "两脚对称件（电阻/电容/电感/无极性二极管）的贴片旋转角与器件位姿相差 180°；电气上等价，不影响贴装。",
        "hint": "无需修改 CPL；若封装实际有极性（如钽电容、LED），按 CPL_ROTATION_MISMATCH 处理。"
    },
    "CPL_POSE_ORIGIN_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "info",
        "meaning": "器件位姿属性的原点与焊盘几何中心相差超过 1mm，而 CPL 坐标与焊盘几何一致，属位姿源口径差，不是贴片文件写错。",
        "hint": "以焊盘几何为准；如确认位姿属性原点设置异常，可在 EDA 里修正器件原点。"
    },
    "ARTWORK_PAD_NO_COPPER": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘在对应 Gerber 层上没有采样到铜：漏画焊盘，或整层偏出焊盘位置。",
        "hint": "核对该层 Gerber 中焊盘是否有闪光/铺铜，确认焊盘是否被误删。"
    },
    "ARTWORK_OPEN": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "同一焊盘的各层落在互不连通的铜岛上，或同一网络在 artwork 上分裂成多块：开路。",
        "hint": "检查金属化孔是否把层连通，以及该网络在 Gerber 里是否断线。"
    },
    "ARTWORK_SHORT": {
        "category": "artwork 物理连通",
        "severity": "blocker",
        "meaning": "artwork 上不同网络连成了同一块铜：短路，必须先修再投板。",
        "hint": "定位同铜区上的多个网络，检查铺铜/走线是否误连。"
    },
    "ARTWORK_PAD_INCOMPLETE": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘自身没有闪光，或有效铜覆盖率低于 25%：漏画焊盘、焊盘被裁，或整层偏出焊盘位置。",
        "hint": "对照 IPC 坐标看该焊盘位置有没有闪光；整层偏移会同时触发多条 ARTWORK_PAD_POSITION。"
    },
    "ARTWORK_PAD_OFFSET": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘铜中心相对设计位置偏移超过 0.15mm：层偏/对位误差。",
        "hint": "检查 Gerber 导出是否有层偏移，或封装焊盘坐标本身是否被改。"
    },
    "ARTWORK_PAD_POSITION": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "Gerber 闪光位置与 IPC-356 焊盘坐标相差超过 0.05mm：层偏或坐标导错。",
        "hint": "对比 IPC-356 与 Gerber 的坐标来源，确认是否有整层偏移。"
    },
    "STACKUP_COPPER_LAYER_MISMATCH": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "叠层定义的铜层数与 Gerber 铜层数不一致。",
        "hint": "确认叠层设置与实际导出层是否一致，避免板厂按错层数生产。"
    },
    "STACKUP_THICKNESS_SUSPECT": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "叠层总厚度超出 0.4–6.0mm 的常见范围。",
        "hint": "核对叠层单位（mil/mm）与各层厚度设置。"
    },
    "CPL_REFDES_EXTRA": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "贴片坐标里有这个位号，PCB 焊盘里找不到。",
        "hint": "确认该位号是否已被删除，或 CPL 导出了其他工程的内容。"
    },
    "CPL_REFDES_MISSING": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "PCB 焊盘上有这个位号，贴片坐标里缺失。",
        "hint": "确认该器件是否被标记为不贴（DNP），否则会漏贴。"
    },
    "CPL_COMPONENT_MISSING": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "PCB 器件位姿里有这个器件，贴片坐标缺失：会漏贴。",
        "hint": "重新导出 CPL，确认导出范围与 PCB 器件列表一致。"
    },
    "CPL_COMPONENT_EXTRA": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "贴片坐标里有这个器件，PCB 器件位姿里没有。",
        "hint": "确认该行是否属于其他工程或已删除器件。"
    },
    "CPL_POSITION_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片坐标与 PCB 器件位姿相差超过 0.10mm。",
        "hint": "检查 CPL 导出原点/单位与 PCB 坐标是否一致。"
    },
    "CPL_ROTATION_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片旋转角与 PCB 位姿相差超过 1 度：会贴错方向。",
        "hint": "核对 CPL 的旋转基准（是否含 90/180 度补偿）与器件极性。"
    },
    "CPL_SIDE_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片文件标注的板面（顶层/底层）与 PCB 器件位姿不一致。",
        "hint": "确认该器件是否被误翻面，或 CPL 的板面列导出错误。"
    },
    "BOM_REFDES_EXTRA": {
        "category": "BOM",
        "severity": "warn",
        "meaning": "BOM 里有这个位号，PCB 焊盘里找不到。",
        "hint": "确认该行是否属于其他工程或已删除器件。"
    },
    "BOM_REFDES_MISSING": {
        "category": "BOM",
        "severity": "error",
        "meaning": "PCB 焊盘上有这个位号，BOM 里缺失：会漏贴。",
        "hint": "补齐 BOM 位号或标记不贴（DNP）。"
    },
    "PLANE_LAYER_UNMODELED": {
        "category": "artwork 物理连通",
        "severity": "info",
        "meaning": "整层铺铜的内层平面（铜占板面比例过高）不参与连通性模型；这些层的负片/挖空语义尚不能可靠建模，本次不判定，信号层结论不受影响。",
        "hint": "需要判断平面层时，人工在 Gerber 查看器核对平面分割与热焊盘。"
    },
    "HOLE_SPAN_UNKNOWN": {
        "category": "叠层与工艺",
        "severity": "info",
        "meaning": "铜层数超过 2 层且盲孔/埋孔/背钻未建模：跨层连接按全通孔假设处理，属于未知跨度，本次不判定。",
        "hint": "提供叠层与孔跨度的设计文件，或在 EDA 里确认没有盲埋孔后人工接受该假设。"
    },
    "DRILL_HOLE_MISSING": {
        "category": "叠层与工艺",
        "severity": "error",
        "meaning": "金属化孔焊盘在钻孔文件里没有对应的孔（1mm 内找不到）。钻孔文件是独立物理事实，与连通性建模无关。",
        "hint": "确认钻孔文件是否为该 PCB 导出；确实缺孔时板厂会漏钻，焊盘无法导通。"
    },
    "DRILL_HOLE_OFFSET": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "钻孔中心与焊盘中心偏移 >0.15mm（>0.35mm 判 error）；会削环宽、破盘。",
        "hint": "检查钻孔文件原点/单位是否与 Gerber 一致，或是否为孔位导错。"
    },
    "ARTWORK_OPEN_LOW_IMPACT": {
        "category": "artwork 物理连通",
        "severity": "warn",
        "meaning": "网络在纯铜模型上分裂，但被隔离的只有两脚无源器件（LED 阴极、滤波电容、限流电阻）；"
        "影响的是指示或局部去耦，不阻断整板功能。",
        "hint": "确认这些器件是否必装；必装时核对铺铜/走线是否真的漏连。"
    },
    "DUPLICATE_REFDES_IDENTITY": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "同一位号对应多个物理器件（例如一块板里有 12 个 C1）。位号+引脚号不再唯一标识器件，按位号做的网表与贴片对账会把它们压成一个。",
        "hint": "在 EDA 里重新编号（re-annotate）后重新导出；未修复前，涉及这些位号的合并/分裂结论不判定。"
    },
    "CPL_INSTANCE_COUNT_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "重复位号在 PCB 上的物理实例数与贴片文件行数不一致，会出现漏贴或错贴。",
        "hint": "核对贴片文件是否为该 PCB 导出、是否漏了重复位号中的某几个实例。"
    },
    "SIGNOFF_SCOPE_PARTIAL": {
        "category": "服务",
        "severity": "info",
        "meaning": "本次签核的证据范围不完整（缺网表/焊盘/IPC，或跳过了物理连通性检查）；结论只覆盖已检查的部分。",
        "hint": "补齐缺失的源文件后重跑；只看源侧用 --no-artwork 时结论不代表物理铜正确。"
    },
    "BOM_SCOPE_EXCLUDED": {
        "category": "BOM",
        "severity": "info",
        "meaning": "这些器件按角色不进 BOM（addIntoBom=false 的选贴/不贴件、安装孔、测试点），已排除在 BOM 对账之外。",
        "hint": "确认这些器件确实不贴；如果要贴，在 EDA 里把它们加进 BOM 后重新导出。"
    },
    "ARTWORK_FOOTPRINT_POSITION": {
        "category": "artwork 物理连通",
        "severity": "warn",
        "meaning": "无焊盘号的模块类封装（如植球模块、多脚模块）在 Gerber 上整体匹配不佳；逐焊盘身份无法确认，只能给封装级提示。",
        "hint": "在 EDA 或 Gerber 查看器里目视核对这颗封装的焊盘位置是否整体偏移。"
    },
    "BOM_COMPONENT_MISSING": {
        "category": "BOM",
        "severity": "error",
        "meaning": "PCB 器件位姿里有这个器件，BOM 里缺失：会漏料。",
        "hint": "重新导出 BOM，确认位号范围与 PCB 器件列表一致。"
    },
    "BOM_COMPONENT_EXTRA": {
        "category": "BOM",
        "severity": "warn",
        "meaning": "BOM 里有这个器件，PCB 器件位姿里没有。",
        "hint": "确认该行是否属于其他工程或已删除器件。"
    },
    "SIGNOFF_CRASH": {
        "category": "服务",
        "severity": "blocker",
        "meaning": "签核流程自身异常，结论不可用（verdict 为 UNKNOWN）。",
        "hint": "把 error 与 evidence.traceback 反馈给维护者，并附上制造包来源。"
    },
    "ARTWORK_PAD_SMALL": {
        "category": "artwork 物理连通",
        "severity": "warn",
        "meaning": "焊盘铜覆盖率在 25% 到 75% 之间：常见于阻焊开窗偏大或焊盘被机械裁切。",
        "hint": "确认焊盘设计尺寸与导出设置；若只是阻焊扩张，可人工确认后放行。"
    },
    "ARTWORK_OPEN_SKIPPED": {
        "category": "artwork 物理连通",
        "severity": "info",
        "meaning": "该网络缺少可采样的焊盘（例如只在 IPC-356 里没有测试点），无法从 artwork 侧判定开路。",
        "hint": "不影响其它网络的判定；需要人工确认或补充测试点后再复查。"
    },
    "ARTWORK_MODEL_LOW_CONFIDENCE": {
        "category": "artwork 物理连通",
        "severity": "warn",
        "meaning": "artwork 与设计侧冲突过多（≥3 个网络且占比 >5%），铺铜/异形铜让连通性模型不可靠，当轮降级为提示。",
        "hint": "不要把它当作通过：人工复核该板铺铜写法，或改用支持该写法的方法后再判定。"
    },
    "IPC_COVERAGE_PARTIAL": {
        "category": "网表一致性",
        "severity": "warn",
        "meaning": "IPC-D-356A 只覆盖了部分 PCB 引脚（平面网络常常没有测试点），本版只对交集做网表对账。",
        "hint": "未覆盖部分由 artwork 侧负责；若覆盖比例过低，结论可信度要相应下调。"
    },
    "S1_S2_PIN_NOTE": {
        "category": "网表一致性",
        "severity": "info",
        "meaning": "原理图与 PCB 存在引脚级差异（已限量提示），多为脚号镜像、位号重命名或导出别名。",
        "hint": "结合拓扑判定看：若 S1_S2_TOPOLOGY_MISMATCH 没报，通常只是命名/编号差异。"
    },
    "S1_S2_TOPOLOGY_MISMATCH": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "原理图与 PCB 的器件端点拓扑不一致：同一网络接的端点集合不同，属于真实连接差异。",
        "hint": "按位号与引脚回到 EDA 核对，确认是改版未同步还是导出问题。"
    },
    "STACKUP_MULTILAYER_ASSUMPTION": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "该板铜层数超过 2 层，已按“通孔连通所有铜层”的假设建模；盲孔/埋孔未建模。",
        "hint": "若板上有盲孔/埋孔，跨层连通结论需人工复核；普通通孔板可把这条当作口径提示。"
    },
    "RASTER_RES_COARSENED": {
        "category": "叠层与工艺",
        "severity": "info",
        "meaning": "板面积超过像素上限，为避免内存与耗时爆炸，按面积等比放粗栅格分辨率。",
        "hint": "细于该分辨率的细颈/间隙可能漏检；需要高精度时对大板单独切区域签核。"
    },
    "MULTI_BOARD_PARTIAL": {
        "category": "网表一致性",
        "severity": "warn",
        "meaning": "工程含多个 Board/PCB，本制造包只包含其中一个 PCB，原理图网表却覆盖整个工程。",
        "hint": "本次跳过 S1↔S2 与设计侧对账，artwork 改用 PCB 焊盘划分；需要完整对账请按 Board 分别导出。"
    }
}


def lookup(code: str) -> dict | None:
    """按代码查解释；大小写不敏感。"""
    return SIGNOFF_CODES.get((code or "").strip().upper())


def explain_payload() -> dict:
    """MCP / CLI 共用的结构化返回。"""
    return {
        "ok": True,
        "count": len(SIGNOFF_CODES),
        "codes": SIGNOFF_CODES,
        "severity_labels": SEVERITY_LABELS,
        "verdicts": VERDICT_LABELS,
        "note": "code 是稳定契约；解释文案可能随版本调整，机器处理请引用 code。",
    }
