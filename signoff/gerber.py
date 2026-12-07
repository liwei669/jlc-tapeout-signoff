"""RS-274X（Gerber）几何解析：文本 -> GerberImage。

只产出"几何事实"，不做栅格化、不做连通性、不判断对错：
    Flash（D03 闪光）、Draw（D01 线段 / 已离散化的圆弧段）、Region（G36/G37 区域）。

支撑范围（嘉立创EDA专业版与常见 CAM 导出）：
    %FS<L|T><A|I>X<int><dec>Y<int><dec>*%   坐标格式（省略前导零 / 尾随零、绝对 / 增量）
    %MOMM*% / %MOIN*%                       单位（内部统一换算成 mm）
    %ADD..C/R/O/P,..*%                      光圈
    %AM..%                                  光圈宏（圆 / 线 / 中心矩形 / 轮廓 / 多边形 / 靶标 / 热焊盘）
    %LPD*% / %LPC*%                         极性（dark / clear）
    G01 / G02 / G03、G74 / G75              线性 / 圆弧插补与单多象限
    G36 / G37                               区域填充（含圆弧边）
    M02                                     文件结束

输出约定：
    - 坐标为毫米，保留 4 位小数。
    - Draw.width 为线宽 mm；矩形/椭圆光圈画线时按短边近似（Gerber 语义里笔形光圈就是
      短边宽度，长边方向不影响扫描线）。
    - Flash.w/h 为光圈外形的外接尺寸 mm；光圈宏只能给包围盒，shape 记为 "macro"。
    - Region.points 为闭合多边形顶点，首尾不重复（隐含闭合）。
    - 遇到不支持的指令一律记入 GerberImage.warnings 后跳过，绝不抛异常中断。

明确不支持（记 warning 后跳过）：
    %SR*% 重复块、%OF / %SF / %MI / %IR / %AS / %LM / %LR / %LS*% 图像变换、%AB*% 光圈块。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

try:  # 作为包导入（signoff.gerber），同时允许同目录直接运行
    from .models import Draw, Flash, GerberImage, Region
except ImportError:  # pragma: no cover - 仅方便手工调试
    from models import Draw, Flash, GerberImage, Region  # type: ignore

__all__ = ["parse_gerber", "load_gerber_zip", "LAYER_SUFFIX_MAP", "layer_name_for"]

TAU = math.pi * 2.0

# 缺省坐标格式：嘉立创EDA常用 4.5（4 位整数 + 5 位小数，单位 mm）
DEFAULT_INT_DIGITS = 4
DEFAULT_DEC_DIGITS = 5

# 圆弧离散化：每段 <=5°，且弦高 <=0.02mm
_MAX_SEG_ANGLE = math.radians(5.0)
_MAX_SAGITTA = 0.02
_MAX_ARC_SEGMENTS = 4000

_EPS = 1e-9

# 文件后缀 -> 规范层名。内层 G1..G9（含 GL1..GL9 老写法）映射成 inner1..inner9。
LAYER_SUFFIX_MAP: dict[str, str] = {
    ".gtl": "top",
    ".gbl": "bottom",
    ".gts": "top_mask",
    ".gbs": "bottom_mask",
    ".gto": "top_silk",
    ".gbo": "bottom_silk",
    ".gtp": "top_paste",
    ".gbp": "bottom_paste",
    ".gko": "outline",
    ".gdd": "drill_drawing",
    ".gdl": "document",
}
for _n in range(1, 10):
    LAYER_SUFFIX_MAP[f".g{_n}"] = f"inner{_n}"
    LAYER_SUFFIX_MAP[f".gl{_n}"] = f"inner{_n}"

# zip 里可能出现的其它 Gerber 后缀（未知的仍按后缀留名）
_EXTRA_GERBER_SUFFIXES = frozenset({".gbr", ".ger", ".art", ".pho", ".gdo", ".grb"})
_GERBER_SUFFIXES = frozenset(LAYER_SUFFIX_MAP) | _EXTRA_GERBER_SUFFIXES

# 一条普通（非 % 扩展）命令的字母 + 数值对，例如 G01X-472186Y600000D02
_WORD_RE = re.compile(r"([A-Za-z])\s*([+-]?[0-9]*\.?[0-9]+)?")
# G04 / G4 注释
_COMMENT_RE = re.compile(r"^G0?4(?![0-9])", re.IGNORECASE)


def _r4(value: float) -> float:
    """按 4 位小数取整（输出约定）。"""
    return round(float(value), 4)


def layer_name_for(filename: str) -> str:
    """把 zip 成员文件名映射成规范层名（未知后缀用去掉点的后缀）。"""
    suffix = Path(filename).suffix.lower()
    if suffix in LAYER_SUFFIX_MAP:
        return LAYER_SUFFIX_MAP[suffix]
    return suffix.lstrip(".") or "unknown"


# ---------------------------------------------------------------------------
# 光圈与光圈宏
# ---------------------------------------------------------------------------

@dataclass
class _Aperture:
    """解析期光圈定义，尺寸已换算成 mm。"""

    code: int
    shape: str  # circle | rect | obround | polygon | macro
    w: float = 0.0
    h: float = 0.0
    rotation: float = 0.0
    vertices: int = 0
    macro: str = ""
    hole: float = 0.0


def _macro_eval(expr: str, params: list[float]) -> float:
    """计算光圈宏里的数值表达式。

    支持：数字、$1..$n 变量、+ - x / 与括号（Gerber 宏里用 x 表示乘法）。
    非法表达式抛 ValueError，由调用方记 warning 后跳过。
    """
    s = (expr or "").replace(" ", "").replace("\t", "")
    pos = 0

    def parse_expr() -> float:
        nonlocal pos
        val = parse_term()
        while pos < len(s) and s[pos] in "+-":
            op = s[pos]
            pos += 1
            rhs = parse_term()
            val = val + rhs if op == "+" else val - rhs
        return val

    def parse_term() -> float:
        nonlocal pos
        val = parse_factor()
        while pos < len(s) and s[pos] in "xX*/":
            op = s[pos]
            pos += 1
            rhs = parse_factor()
            val = val * rhs if op in "xX*" else val / rhs
        return val

    def parse_factor() -> float:
        nonlocal pos
        if pos < len(s) and s[pos] in "+-":
            op = s[pos]
            pos += 1
            value = parse_factor()
            return -value if op == "-" else value
        if pos < len(s) and s[pos] == "(":
            pos += 1
            value = parse_expr()
            if pos >= len(s) or s[pos] != ")":
                raise ValueError("光圈宏表达式缺少右括号")
            pos += 1
            return value
        if pos < len(s) and s[pos] == "$":
            pos += 1
            start = pos
            while pos < len(s) and s[pos].isdigit():
                pos += 1
            if start == pos:
                raise ValueError("光圈宏缺少变量号")
            idx = int(s[start:pos])
            if not 1 <= idx <= len(params):
                raise ValueError(f"光圈宏变量 ${idx} 超出 ADD 参数个数")
            return params[idx - 1]
        start = pos
        while pos < len(s) and (s[pos].isdigit() or s[pos] == "."):
            pos += 1
        if start == pos:
            raise ValueError(f"无法识别的光圈宏表达式：{expr!r}")
        return float(s[start:pos])

    value = parse_expr()
    if pos != len(s):
        raise ValueError(f"光圈宏表达式尾部多余内容：{expr[pos:]!r}")
    return value


def _rotate_xy(x: float, y: float, deg: float) -> tuple[float, float]:
    if abs(deg) < 1e-12:
        return x, y
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    return x * ca - y * sa, x * sa + y * ca


def _macro_bbox(
    name: str,
    prims: list[str],
    params: list[float],
    warn,
) -> tuple[float, float, float, float] | None:
    """把光圈宏原语折算成外接矩形（原始文件单位，未换算 mm）。

    只做包围盒，不保留宏内部几何——models.Flash 没有多边形字段，这是有意的近似。
    """
    xmin = ymin = float("inf")
    xmax = ymax = float("-inf")
    used = False

    def add(lo_x: float, lo_y: float, hi_x: float, hi_y: float) -> None:
        nonlocal xmin, ymin, xmax, ymax, used
        used = True
        xmin = min(xmin, lo_x)
        ymin = min(ymin, lo_y)
        xmax = max(xmax, hi_x)
        ymax = max(ymax, hi_y)

    for raw in prims:
        raw = (raw or "").strip()
        if not raw:
            continue
        fields = [f.strip() for f in raw.split(",")]
        try:
            code = int(float(fields[0]))
        except (TypeError, ValueError):
            warn(f"光圈宏 {name} 含无法识别的内容：{raw[:40]}")
            continue
        if code == 0:  # 0 = 注释原语
            continue
        try:
            nums = [_macro_eval(f, params) for f in fields[1:] if f]
            if code == 1:  # 1,exposure,diameter,cx,cy[,rotation]
                exposure, diam, cx, cy = nums[0], nums[1], nums[2], nums[3]
                if exposure <= 0:
                    continue
                add(cx - diam / 2, cy - diam / 2, cx + diam / 2, cy + diam / 2)
            elif code in (2, 20):  # 线：2/20,exposure,width,x1,y1,x2,y2[,rotation]
                exposure, width = nums[0], nums[1]
                if exposure <= 0:
                    continue
                rot = nums[6] if len(nums) > 6 else 0.0
                x1, y1 = _rotate_xy(nums[2], nums[3], rot)
                x2, y2 = _rotate_xy(nums[4], nums[5], rot)
                half = abs(width) / 2
                add(min(x1, x2) - half, min(y1, y2) - half,
                    max(x1, x2) + half, max(y1, y2) + half)
            elif code == 21:  # 中心矩形：21,exposure,width,height,cx,cy[,rotation]
                exposure, w, h, cx, cy = nums[0], nums[1], nums[2], nums[3], nums[4]
                if exposure <= 0:
                    continue
                rot = nums[5] if len(nums) > 5 else 0.0
                cx, cy = _rotate_xy(cx, cy, rot)
                a = math.radians(rot)
                bw = abs(w / 2 * math.cos(a)) + abs(h / 2 * math.sin(a))
                bh = abs(w / 2 * math.sin(a)) + abs(h / 2 * math.cos(a))
                add(cx - bw, cy - bh, cx + bw, cy + bh)
            elif code == 22:  # 左下角矩形：22,exposure,width,height,x,y[,rotation]
                exposure, w, h, x, y = nums[0], nums[1], nums[2], nums[3], nums[4]
                if exposure <= 0:
                    continue
                rot = nums[5] if len(nums) > 5 else 0.0
                cx, cy = _rotate_xy(x + w / 2, y + h / 2, rot)
                a = math.radians(rot)
                bw = abs(w / 2 * math.cos(a)) + abs(h / 2 * math.sin(a))
                bh = abs(w / 2 * math.sin(a)) + abs(h / 2 * math.cos(a))
                add(cx - bw, cy - bh, cx + bw, cy + bh)
            elif code == 4:  # 轮廓：4,exposure,n,x1,y1,...,xn,yn[,rotation]
                exposure = nums[0]
                if exposure <= 0:
                    continue
                rest = nums[2:]
                # 有的生成器会把首顶点在末尾再写一遍（点数 = n+1），
                # 这里按字段奇偶判断，避免把最后一个顶点误当成 rotation。
                if len(rest) % 2 == 1:
                    rot = rest[-1]
                    coords = rest[:-1]
                else:
                    rot = 0.0
                    coords = rest
                if len(coords) < 6:
                    warn(f"光圈宏 {name} 的轮廓原语点数不足，已跳过")
                    continue
                for k in range(len(coords) // 2):
                    px, py = _rotate_xy(coords[2 * k], coords[2 * k + 1], rot)
                    add(px, py, px, py)
            elif code == 5:  # 多边形：5,exposure,n,cx,cy,diameter[,rotation]
                exposure = nums[0]
                n = max(3, int(round(nums[1])))
                cx, cy, diam = nums[2], nums[3], nums[4]
                if exposure <= 0:
                    continue
                rot = nums[5] if len(nums) > 5 else 0.0
                radius = diam / 2
                for k in range(n):
                    ang = math.radians(rot) + TAU * k / n
                    add(cx + radius * math.cos(ang), cy + radius * math.sin(ang),
                        cx + radius * math.cos(ang), cy + radius * math.sin(ang))
            elif code == 6:  # 靶标：6,exposure,cx,cy,outer,ring,gap,maxrings,cross_thickness,cross_len[,rotation]
                exposure, cx, cy, outer = nums[0], nums[1], nums[2], nums[3]
                if exposure <= 0:
                    continue
                cross = nums[8] if len(nums) > 8 else 0.0
                radius = max(abs(outer) / 2, abs(cross) / 2)
                add(cx - radius, cy - radius, cx + radius, cy + radius)
            elif code == 7:  # 热焊盘：7,exposure,cx,cy,outer,inner,gap[,rotation]
                exposure, cx, cy, outer = nums[0], nums[1], nums[2], nums[3]
                if exposure <= 0:
                    continue
                radius = abs(outer) / 2
                add(cx - radius, cy - radius, cx + radius, cy + radius)
            else:
                warn(f"光圈宏 {name} 含未支持的原语 {code}，已跳过该原语")
        except (IndexError, ValueError, ZeroDivisionError) as exc:
            warn(f"光圈宏 {name} 的原语解析失败（{exc}），已跳过：{raw[:40]}")

    if not used:
        return None
    return xmin, ymin, xmax, ymax


# ---------------------------------------------------------------------------
# Gerber 解析器
# ---------------------------------------------------------------------------

class _GerberParser:
    """一次解析的状态机；实例不跨文件复用。"""

    def __init__(self, layer: str, source: str) -> None:
        self.layer = layer
        self.image = GerberImage(layer=layer, source=source, units="mm")
        # 坐标格式 / 单位
        self.int_digits = DEFAULT_INT_DIGITS
        self.dec_digits = DEFAULT_DEC_DIGITS
        self.zero_mode = "L"       # L = 省略前导零（左补零）；T = 省略尾随零（右补零）
        self.notation = "A"        # A = 绝对；I = 增量
        self.unit_scale = 1.0      # 文件单位 -> mm
        self._fs_seen = False
        self._unit_seen = False
        # 图形状态
        self.apertures: dict[int, _Aperture] = {}
        self.macros: dict[str, list[str]] = {}
        self.current_aperture: int | None = None
        self.cur_x = 0.0
        self.cur_y = 0.0
        self.interp = 1            # 1 线性 / 2 顺时针 / 3 逆时针
        self.multi_quadrant = False
        self.region_mode = False
        self.contours: list[list[tuple[float, float]]] = []
        self.contour: list[tuple[float, float]] = []
        self.dark = True
        self.stopped = False
        self._warned: set[str] = set()
        # 光圈宏使用统计：{宏名: {(宽, 高), ...}}，解析结束后统一汇总成一条警告
        self.macro_uses: dict[str, set[tuple[float, float]]] = {}

    # -- 基础工具 ----------------------------------------------------------

    def warn(self, message: str) -> None:
        """同样的警告只记一次，避免几十万行坐标把 warnings 撑爆。"""
        if message in self._warned:
            return
        self._warned.add(message)
        self.image.warnings.append(message)

    # -- 入口 --------------------------------------------------------------

    def parse(self, text: str) -> GerberImage:
        if text.startswith("\ufeff"):
            text = text[1:]
        self._scan(text or "")
        if self.region_mode:
            self.warn("G36 区域未用 G37 闭合，已按文件末尾强制闭合")
            self._region_end()
        self._macro_summary()
        return self.image

    def _macro_summary(self) -> None:
        """每个用到光圈宏的层汇总一条警告：宏内部几何没有保留，只给了包围盒。"""
        for name, sizes in self.macro_uses.items():
            ordered = sorted(sizes)
            shown = "、".join(f"{w}x{h}" for w, h in ordered[:5])
            suffix = "" if len(ordered) <= 5 else f" 等 {len(ordered)} 种尺寸"
            self.image.warnings.append(
                f"光圈宏 {name} 以包围盒近似（{shown}{suffix}），内部几何未保留"
            )

    def _scan(self, text: str) -> None:
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if ch in " \t\r\n\f\v":
                i += 1
                continue
            if ch == "%":
                end = text.find("%", i + 1)
                if end < 0:
                    self.warn("文件末尾存在未闭合的 %...% 扩展块，已忽略")
                    break
                self._extended(text[i + 1:end])
                i = end + 1
                if self.stopped:
                    break
                continue
            end = text.find("*", i)
            if end < 0:
                tail = text[i:].strip()
                if tail:
                    self._regular(tail)
                break
            self._regular(text[i:end])
            i = end + 1
            if self.stopped:
                break

    # -- % 扩展指令 --------------------------------------------------------

    def _extended(self, body: str) -> None:
        """处理一个 %...% 块；块内可以用 * 拆成多条（AM 宏除外）。"""
        macro_name: str | None = None
        macro_lines: list[str] = []
        for token in body.split("*"):
            token = token.strip()
            if not token:
                continue
            upper = token.upper()
            if upper.startswith("AM") and len(token) > 2:
                macro_name = token[2:]
                macro_lines = []
                continue
            if macro_name is not None:
                macro_lines.append(token)
                continue
            self._extended_command(token)
        if macro_name is not None:
            if macro_lines:
                self.macros[macro_name] = macro_lines
            else:
                self.warn(f"光圈宏 {macro_name} 没有原语定义，已忽略")

    def _extended_command(self, token: str) -> None:
        upper = token.upper()
        if upper.startswith("FS"):
            self._parse_fs(token[2:])
        elif upper.startswith("MO"):
            self._parse_mo(token[2:])
        elif upper.startswith("AD"):
            self._parse_ad(token[2:])
        elif upper == "LPD":
            self.dark = True
        elif upper == "LPC":
            self.dark = False
        elif upper[:2] in ("TF", "TA", "TO", "TD"):
            return  # X2 属性，与几何无关
        elif upper.startswith("IP"):
            if not upper.startswith("IPPOS"):
                self.warn("不支持 %IPNEG*%（负像），已按正像处理")
        elif upper.startswith(("SR", "OF", "SF", "MI", "IR", "AS", "LM", "LR", "LS", "AB")):
            self.warn(f"不支持图形变换指令 %{token[:12]}*%，已跳过（几何可能整体偏移/缩放）")
        elif upper.startswith(("LN", "IN")):
            return  # 层名 / 图像名，与几何无关
        elif not upper:
            return
        else:
            self.warn(f"未识别的扩展指令 %{token[:20]}*%，已跳过")

    def _parse_fs(self, body: str) -> None:
        m = re.match(r"([LT])([AI])X(\d)(\d)(?:Y(\d)(\d))?$", body.strip(), re.IGNORECASE)
        if not m:
            self.warn(f"无法解析坐标格式 %FS{body}*%，改用默认 4.5 格式")
            return
        self.zero_mode = m.group(1).upper()
        self.notation = m.group(2).upper()
        self.int_digits = int(m.group(3))
        self.dec_digits = int(m.group(4))
        if m.group(5) and m.group(6):
            if (int(m.group(5)), int(m.group(6))) != (self.int_digits, self.dec_digits):
                self.warn("X/Y 坐标格式不一致，按 X 的格式解析")
        self._fs_seen = True

    def _parse_mo(self, body: str) -> None:
        mode = body.strip().upper()
        if mode.endswith("MM"):
            self.unit_scale = 1.0
            self._unit_seen = True
        elif mode.endswith("IN"):
            self.unit_scale = 25.4
            self._unit_seen = True
        else:
            self.warn(f"无法解析单位 %MO{body}*%，按毫米处理")

    def _parse_ad(self, body: str) -> None:
        m = re.match(r"D?(\d+)([A-Za-z_.$][\w.$]*)(?:,(.*))?$", body.strip())
        if not m:
            self.warn(f"无法解析光圈定义 %AD{body}*%，已跳过")
            return
        code = int(m.group(1))
        name = m.group(2)
        raw_params = (m.group(3) or "").strip()
        parts = [p for p in re.split(r"[Xx]", raw_params)] if raw_params else []
        nums: list[float] = []
        for part in parts:
            try:
                nums.append(float(part))
            except ValueError:
                self.warn(f"光圈 D{code} 的参数不是数字（{part}），已跳过")
                return

        upper = name.upper()
        if upper == "C":
            if not nums:
                self.warn(f"圆光圈 D{code} 缺直径，已跳过")
                return
            hole = nums[1] * self.unit_scale if len(nums) > 1 else 0.0
            if len(nums) > 1:
                self.warn(f"圆光圈 D{code} 的中心孔参数未保留（只保留外形直径）")
            self.apertures[code] = _Aperture(
                code=code, shape="circle",
                w=nums[0] * self.unit_scale, h=nums[0] * self.unit_scale, hole=hole,
            )
        elif upper == "R":
            if len(nums) < 2:
                self.warn(f"矩形光圈 D{code} 参数不足，已跳过")
                return
            self.apertures[code] = _Aperture(
                code=code, shape="rect", w=nums[0] * self.unit_scale, h=nums[1] * self.unit_scale,
            )
        elif upper == "O":
            if len(nums) < 2:
                self.warn(f"椭圆光圈 D{code} 参数不足，已跳过")
                return
            self.apertures[code] = _Aperture(
                code=code, shape="obround", w=nums[0] * self.unit_scale, h=nums[1] * self.unit_scale,
            )
        elif upper == "P":
            if len(nums) < 1:
                self.warn(f"多边形光圈 D{code} 缺外径，已跳过")
                return
            vertices = int(round(nums[1])) if len(nums) > 1 else 3
            rotation = nums[2] if len(nums) > 2 else 0.0
            hole = nums[3] * self.unit_scale if len(nums) > 3 else 0.0
            self.warn(
                f"多边形光圈 D{code} 的顶点数（{vertices}）未保留，只保留外接尺寸"
            )
            self.apertures[code] = _Aperture(
                code=code, shape="polygon",
                w=nums[0] * self.unit_scale, h=nums[0] * self.unit_scale,
                rotation=rotation, vertices=vertices, hole=hole,
            )
        else:
            self._parse_ad_macro(code, name, nums)

    def _parse_ad_macro(self, code: int, name: str, params: list[float]) -> None:
        prims = self.macros.get(name)
        if prims is None:
            self.warn(f"光圈 D{code} 引用了未定义的光圈宏 {name}，已跳过")
            return
        bbox = _macro_bbox(name, prims, params, self.warn)
        if bbox is None:
            self.warn(f"光圈宏 {name} 的包围盒无法确定（无支持的暗原语），D{code} 已跳过")
            return
        xmin, ymin, xmax, ymax = bbox
        w = (xmax - xmin) * self.unit_scale
        h = (ymax - ymin) * self.unit_scale
        self.macro_uses.setdefault(name, set()).add((_r4(w), _r4(h)))
        self.apertures[code] = _Aperture(
            code=code, shape="macro", w=w, h=h, macro=name,
        )

    # -- 普通指令 ----------------------------------------------------------

    def _regular(self, cmd: str) -> None:
        cmd = cmd.strip()
        if not cmd:
            return
        if _COMMENT_RE.match(cmd):
            return
        pending: dict[str, float] = {}
        dcode: int | None = None
        for letter, value in _WORD_RE.findall(cmd):
            up = letter.upper()
            if up == "G":
                self._g_code(value, cmd)
            elif up in ("X", "Y"):
                if not value:
                    self.warn(f"坐标缺少数值：{cmd[:60]}")
                    continue
                coord = self._decode(value)
                if self.notation == "I":
                    coord += self.cur_x if up == "X" else self.cur_y
                pending[up] = coord
            elif up in ("I", "J"):
                if not value:
                    continue
                pending[up] = self._decode(value)
            elif up == "D":
                if not value:
                    self.warn(f"D 码缺少数值：{cmd[:60]}")
                    continue
                dv = int(float(value))
                if dv >= 10:
                    self.current_aperture = dv
                elif dv in (1, 2, 3):
                    dcode = dv
                else:
                    self.warn(f"不支持的 D 码 D{dv:02d}，已跳过")
            elif up == "M":
                if value:
                    mv = int(float(value))
                    if mv in (0, 1, 2):
                        self.stopped = True
            elif up == "N":
                continue  # 序号，忽略
            else:
                self.warn(f"未识别的命令字 {letter}，相关内容已跳过")
        if dcode is not None:
            self._operate(dcode, pending)

    def _g_code(self, value: str | None, cmd: str) -> None:
        if not value:
            self.warn(f"G 码缺少数值：{cmd[:60]}")
            return
        try:
            g = int(float(value))
        except ValueError:
            self.warn(f"G 码不是数字：{cmd[:60]}")
            return
        if g in (1, 2, 3):
            self.interp = g
        elif g == 4:
            return  # 注释
        elif g == 70:
            self.unit_scale = 25.4
            self.warn("使用了已废弃的 G70（英寸），已按英寸处理")
        elif g == 71:
            self.unit_scale = 1.0
            self.warn("使用了已废弃的 G71（毫米），已按毫米处理")
        elif g == 74:
            self.multi_quadrant = False
        elif g == 75:
            self.multi_quadrant = True
        elif g == 36:
            self._region_start()
        elif g == 37:
            self._region_end()
        elif g == 90:
            self.notation = "A"
        elif g == 91:
            self.notation = "I"
        elif g in (54, 55):
            return  # 光圈选择 / 预备闪光，D 码已覆盖
        else:
            self.warn(f"未支持的 G 代码 G{g:02d}，已跳过")

    def _decode(self, text: str) -> float:
        """把一个坐标字换算成 mm（考虑前导/尾随零省略与单位）。"""
        if not self._fs_seen:
            self.warn(f"未声明 %FS*% 坐标格式，按 {self.int_digits}.{self.dec_digits} 解析")
            self._fs_seen = True
        if not self._unit_seen:
            self.warn("未声明 %MO*% 单位，按毫米解析")
            self._unit_seen = True
        neg = text.startswith("-")
        body = text.lstrip("+-")
        if not body:
            return 0.0
        if "." in body:
            value = float(body)
        else:
            total = self.int_digits + self.dec_digits
            if self.zero_mode == "T":
                body = body.ljust(total, "0")
            else:
                body = body.rjust(total, "0")
            value = int(body) / (10 ** self.dec_digits)
        if neg:
            value = -value
        return value * self.unit_scale

    # -- 图元操作 ----------------------------------------------------------

    def _operate(self, dcode: int, pending: dict[str, float]) -> None:
        x = pending.get("X", self.cur_x)
        y = pending.get("Y", self.cur_y)
        has_end = "X" in pending or "Y" in pending

        if dcode == 2:  # 移动
            self.cur_x, self.cur_y = x, y
            if self.region_mode:
                self._push_contour(self.contour)
                self.contour = [(_r4(x), _r4(y))]
            return

        if dcode == 3:  # 闪光
            self.cur_x, self.cur_y = x, y
            if self.region_mode:
                self.warn("区域模式（G36）内出现 D03 闪光，按忽略处理")
                return
            self._flash(x, y)
            return

        # dcode == 1 画线
        if not has_end and "I" not in pending and "J" not in pending:
            return
        if self.interp in (2, 3):
            points = self._arc_points(
                self.cur_x, self.cur_y, x, y,
                pending.get("I", 0.0), pending.get("J", 0.0),
                cw=(self.interp == 2),
            )
        else:
            points = [(_r4(x), _r4(y))]

        if self.region_mode:
            if not self.contour:
                self.contour = [(_r4(self.cur_x), _r4(self.cur_y))]
            self.contour.extend(points)
        else:
            ap = self._current_aperture()
            width = self._stroke_width(ap)
            prev_x, prev_y = _r4(self.cur_x), _r4(self.cur_y)
            for px, py in points:
                feat = Draw(
                    x1=prev_x, y1=prev_y, x2=px, y2=py,
                    width=width, layer=self.layer, dark=self.dark,
                )
                self.image.draws.append(feat)
                self.image.sequence.append(feat)
                prev_x, prev_y = px, py
        self.cur_x, self.cur_y = x, y

    def _current_aperture(self) -> _Aperture | None:
        if self.current_aperture is None:
            self.warn("D01/D03 之前没有选择光圈，该图元线宽/尺寸按 0 处理")
            return None
        ap = self.apertures.get(self.current_aperture)
        if ap is None:
            self.warn(f"使用了未定义的光圈 D{self.current_aperture}，线宽按 0 处理")
            return None
        return ap

    @staticmethod
    def _stroke_width(ap: _Aperture | None) -> float:
        if ap is None:
            return 0.0
        if ap.shape in ("rect", "obround", "macro"):
            return _r4(min(ap.w, ap.h))
        return _r4(ap.w)

    def _flash(self, x: float, y: float) -> None:
        ap = self._current_aperture()
        if ap is None:
            return
        self.image.flashes.append(
            Flash(
                x=_r4(x), y=_r4(y),
                shape=ap.shape,
                w=_r4(ap.w), h=_r4(ap.h),
                rotation=_r4(ap.rotation),
                layer=self.layer, dark=self.dark,
            )
        )
        self.image.sequence.append(self.image.flashes[-1])

    # -- 圆弧 --------------------------------------------------------------

    def _arc_points(
        self, x0: float, y0: float, x1: float, y1: float,
        i_off: float, j_off: float, cw: bool,
    ) -> list[tuple[float, float]]:
        """把一段圆弧离散成折线点（不含起点，含终点）。"""
        cx = x0 + i_off
        cy = y0 + j_off
        radius = math.hypot(x0 - cx, y0 - cy)
        radius_end = math.hypot(x1 - cx, y1 - cy)
        if radius < _EPS:
            self.warn("圆弧半径为 0（I/J 偏移与起点重合），按直线处理")
            return [(_r4(x1), _r4(y1))]
        if abs(radius - radius_end) > max(1e-3, radius * 1e-3):
            self.warn("圆弧起止半径不一致，按起点半径处理")
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        same_point = abs(x1 - x0) < 1e-9 and abs(y1 - y0) < 1e-9
        if same_point:
            delta = -TAU if cw else TAU
        else:
            delta = a1 - a0
            if cw:
                while delta > 0:
                    delta -= TAU
            else:
                while delta < 0:
                    delta += TAU
            if not self.multi_quadrant and abs(delta) > math.pi / 2 + 1e-6:
                self.warn("G74 单象限模式下出现大于 90° 的圆弧，已按多象限语义处理")

        # 段数：同时满足每段 <=5° 与弦高 <=0.02mm
        segments = max(1, int(math.ceil(abs(delta) / _MAX_SEG_ANGLE)))
        if radius > _MAX_SAGITTA:
            ratio = 1.0 - _MAX_SAGITTA / radius
            step = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
            if step > 0:
                segments = max(segments, int(math.ceil(abs(delta) / step)))
        segments = max(1, min(segments, _MAX_ARC_SEGMENTS))

        points: list[tuple[float, float]] = []
        for k in range(1, segments + 1):
            angle = a0 + delta * k / segments
            points.append((_r4(cx + radius * math.cos(angle)),
                           _r4(cy + radius * math.sin(angle))))
        points[-1] = (_r4(x1), _r4(y1))  # 末点用精确终点，避免累积误差
        return points

    # -- 区域（G36 / G37） -------------------------------------------------

    def _region_start(self) -> None:
        if self.region_mode:
            self.warn("G36 嵌套，已忽略内层 G36")
            return
        self.region_mode = True
        self.contours = []
        self.contour = []

    def _region_area(self, points: list[tuple[float, float]]) -> float:
        """多边形面积（鞋带公式）；取绝对值用于区分外轮廓与挖空。"""
        s = 0.0
        n = len(points)
        for i in range(n):
            x1, y1 = points[i]
            x2, y2 = points[(i + 1) % n]
            s += x1 * y2 - x2 * y1
        return abs(s) / 2.0

    @staticmethod
    def _point_in_polygon(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
        """射线法判断点是否在多边形内（用于区分"独立岛"与"挖空"）。"""
        x, y = pt
        inside = False
        n = len(poly)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if (y1 > y) != (y2 > y):
                xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if x < xin:
                    inside = not inside
        return inside

    def _split_region_contours(
        self, contours: list[list[tuple[float, float]]]
    ) -> list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]]:
        """把一个 G36 块里的多个轮廓拆成（外轮廓, 挖空列表）。

        一块里出现多个轮廓有两种情况：铺铜被分成几个互不相连的岛（各自实心），
        或者外轮廓里带挖空（隔离带）。判据是"是否被另一个轮廓包含"：
        被包含的当挖空，不被包含的各自实心 —— 全都当挖空会把岛打成洞。
        """
        parents: list[int | None] = []
        for i, pts in enumerate(contours):
            owner: int | None = None
            for j, other in enumerate(contours):
                if i == j:
                    continue
                if self._point_in_polygon(pts[0], other):
                    if owner is None or self._region_area(contours[owner]) > self._region_area(other):
                        owner = j
            parents.append(owner)
        out: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]] = []
        for i, pts in enumerate(contours):
            if parents[i] is not None:
                continue
            holes = [contours[j] for j in range(len(contours)) if parents[j] == i]
            out.append((pts, holes))
        return out

    def _region_end(self) -> None:
        if not self.region_mode:
            self.warn("G37 未匹配到 G36，已忽略")
            return
        self.region_mode = False
        self._push_contour(self.contour)
        self.contour = []
        contours = self.contours
        self.contours = []
        if not contours:
            return
        # 一个 G36 块里的多个轮廓 = 若干实心岛，和/或外轮廓带的挖空（铺铜给焊盘留的隔离带）。
        # 挖空若被当成实心画上去，会把本该隔离的网络连成一块铜、假报短路。
        parts = self._split_region_contours(contours)
        if len(contours) > 1:
            self.warn(
                f"G36 区域块含 {len(contours)} 个轮廓，按 {len(parts)} 个填充区处理（含挖空）"
            )
        for outer, holes in parts:
            region = Region(points=tuple(outer), layer=self.layer, dark=self.dark, holes=tuple(tuple(h) for h in holes))
            self.image.regions.append(region)
            self.image.sequence.append(region)

    def _push_contour(self, points: list[tuple[float, float]]) -> None:
        cleaned: list[tuple[float, float]] = []
        for p in points:
            if not cleaned or cleaned[-1] != p:
                cleaned.append(p)
        if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
            cleaned.pop()
        if len(cleaned) < 3:
            if cleaned:
                self.warn("G36 区域轮廓少于 3 个顶点，已跳过")
            return
        self.contours.append(cleaned)


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def parse_gerber(text: str, layer: str, source: str = "") -> GerberImage:
    """解析一份 RS-274X 文本，返回该层的几何事实（坐标单位统一为 mm）。"""
    parser = _GerberParser(layer=layer, source=source)
    return parser.parse(text or "")


def load_gerber_zip(path: str | Path) -> dict[str, GerberImage]:
    """解析一个 Gerber 压缩包，返回 {规范层名: GerberImage}。

    - top（GTL）、bottom（GBL）一定产出（前提是压缩包里有这两个成员）；
    - G1..G9 映射为 inner1..inner9；
    - 其它后缀映射到 top_silk / top_mask / outline / drill_drawing / document 等。
    """
    p = Path(path)
    images: dict[str, GerberImage] = {}
    with ZipFile(p) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            suffix = Path(name).suffix.lower()
            if suffix not in _GERBER_SUFFIXES:
                continue
            raw = zf.read(name)
            text = raw.decode("utf-8", errors="replace")
            key = layer_name_for(name)
            image = parse_gerber(text, key, source=f"{p.name}/{name}")
            if key in images:
                n = 2
                while f"{key}_{n}" in images:
                    n += 1
                new_key = f"{key}_{n}"
                image.layer = new_key
                image.warnings.append(f"层名 {key} 在压缩包内重复，改用 {new_key}")
                key = new_key
            images[key] = image
    return images