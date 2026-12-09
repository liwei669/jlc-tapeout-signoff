"""Excellon 钻孔文件解析：文本 -> DrillFile。

只产出"孔的事实"（位置 / 孔径 / 是否镀覆 / 刀具号），不做环宽、孔数统计或连通性判断。

支撑范围：
    M48 头、METRIC / INCH（含 ,LZ / ,TZ 零省略与 0000.00000 格式串）
    TxxC<直径> 刀具定义、Txx 选刀、X..Y.. 坐标（带小数点或不带小数点需补零）
    R<n> 重复上一孔、G85 槽孔（按两端各一个圆孔近似并记 warning）
    G05/G90/G91、M30 结束

明确不支持：
    G00/G01 铣边（rout）路径——记 warning 后忽略该段坐标；
    槽孔几何（椭圆槽）——只保留两端圆孔，不还原槽体。
"""
from __future__ import annotations

import re
from pathlib import Path
from zipfile import ZipFile

try:  # 作为包导入（signoff.excellon），同时允许同目录直接运行
    from .models import DrillFile, Hole
except ImportError:  # pragma: no cover - 仅方便手工调试
    from models import DrillFile, Hole  # type: ignore

__all__ = ["parse_excellon", "load_drills_zip", "DRILL_SUFFIXES"]

# .txt 不参与：订单包里常有说明文件，误解析会产垃圾孔
DRILL_SUFFIXES = (".drl", ".xln", ".exc", ".ncd")

DEFAULT_METRIC_DIGITS = (3, 3)   # 3 位整数 + 3 位小数
DEFAULT_INCH_DIGITS = (2, 4)     # 2 位整数 + 4 位小数

_COORD_RE = re.compile(r"([XY])\s*([+-]?[0-9]*\.?[0-9]+)", re.IGNORECASE)
_TOOL_DEF_RE = re.compile(r"^T(\d+)\s*C([0-9]*\.?[0-9]+)", re.IGNORECASE)
_TOOL_SEL_RE = re.compile(r"^T(\d+)(?:F[0-9.+-]+)?(?:S[0-9.+-]+)?$", re.IGNORECASE)
_REPEAT_RE = re.compile(r"^R(\d+)$", re.IGNORECASE)
_FORMAT_RE = re.compile(r",(\d*)\.(\d+)")
_ZERO_MODE_RE = re.compile(r",(LZ|TZ)\b")


class _ExcellonParser:
    """一次解析的状态机；实例不跨文件复用。"""

    def __init__(self, plated: bool, source: str) -> None:
        self.plated = plated
        self.drill = DrillFile(source=source)
        self.unit_scale = 1.0           # 文件单位 -> mm
        self.int_digits, self.dec_digits = DEFAULT_METRIC_DIGITS
        self.zero_mode = "L"            # L = 省略前导零（左补零）；T = 省略尾随零（右补零）
        self.absolute = True
        self.tools: dict[int, float] = {}
        self.current_tool: int | None = None
        self.last_x = 0.0
        self.last_y = 0.0
        self.stopped = False
        self.rout_mode = False
        self.rout_skipped = 0
        self.slot_count = 0
        self._warned: set[str] = set()

    # -- 基础工具 ----------------------------------------------------------

    def warn(self, message: str) -> None:
        if message in self._warned:
            return
        self._warned.add(message)
        self.drill.warnings.append(message)

    # -- 入口 --------------------------------------------------------------

    def parse(self, text: str) -> DrillFile:
        if text.startswith("\ufeff"):
            text = text[1:]
        for raw_line in text.splitlines():
            if self.stopped:
                break
            line = raw_line.split(";", 1)[0].strip()
            if line.endswith("*"):  # 部分 CAM 会按 Gerber 习惯给每行加 *
                line = line[:-1].strip()
            if not line:
                continue
            self._line(line)

        if self.slot_count:
            self.warn(f"G85 槽孔共 {self.slot_count} 处，按两端各 1 个圆孔近似，槽体几何未保留")
        if self.rout_skipped:
            self.warn(
                f"铣边模式下有 {self.rout_skipped} 条坐标未产出钻孔（G00/G01 路径未还原）"
            )
        if not self.stopped:
            self.warn("钻孔文件缺少 M30 结束符，已按文件末尾结束")
        if not self.drill.holes:
            self.warn("未解析出任何钻孔")
        return self.drill

    # -- 单行 --------------------------------------------------------------

    def _line(self, line: str) -> None:
        upper = line.upper()

        # 头部 / 单位
        if upper.startswith("M48"):
            return
        if line.startswith("%"):
            return
        if upper.startswith("METRIC") or upper.startswith("MM"):
            self._set_unit(metric=True, line=line)
            return
        if upper.startswith("INCH") or upper.startswith("M72"):
            if upper.startswith("M72"):
                self._set_unit(metric=False, line="INCH")
            else:
                self._set_unit(metric=False, line=line)
            return
        if upper.startswith("M71"):
            self._set_unit(metric=True, line="METRIC")
            return

        # 控制码
        if upper in ("M30", "M00"):
            self.stopped = True
            return
        if upper in ("M15", "M16", "M17", "M45", "M46"):
            return  # 刀具抬/落、铣边起停，与孔位无关
        if upper in ("G05", "G05*"):
            self.rout_mode = False
            return
        if upper.startswith("G90"):
            self.absolute = True
            return
        if upper.startswith("G91"):
            self.absolute = False
            self.warn("不支持增量坐标 G91，已按增量语义尝试处理")
            return
        if upper.startswith(("G00", "G01", "G02", "G03")):
            self.rout_mode = True
            self.warn("不支持 G00/G01 铣边路径，该段及其后的坐标已忽略（直到 G05 恢复钻孔模式）")
            return

        # 重复上一孔（R# 表示再打 # 个孔）
        m = _REPEAT_RE.match(line)
        if m:
            count = int(m.group(1))
            for _ in range(max(0, count)):
                self._emit(self.last_x, self.last_y)
            return

        # 刀具定义 / 选择（定义可能出现在头里，也可能出现在正文里）
        m = _TOOL_DEF_RE.match(line)
        if m:
            tool = int(m.group(1))
            diameter = float(m.group(2)) * self.unit_scale
            self.tools[tool] = diameter
            self.current_tool = tool
            return
        m = _TOOL_SEL_RE.match(line)
        if m:
            tool = int(m.group(1))
            if tool not in self.tools:
                self.warn(f"选择刀具 T{tool:02d} 前没有定义直径")
            self.current_tool = tool
            return

        # 坐标行
        if _COORD_RE.search(line):
            self._coordinates(line)
            return

        if upper.startswith(("FMAT", "ICI", "VER", "DETECT", "ATC", "FILE_FORMAT", "TYPE", "LAYER")):
            return
        self.warn(f"未识别的钻孔指令，已跳过：{line[:40]}")

    def _set_unit(self, metric: bool, line: str) -> None:
        if metric:
            self.unit_scale = 1.0
            self.int_digits, self.dec_digits = DEFAULT_METRIC_DIGITS
        else:
            self.unit_scale = 25.4
            self.int_digits, self.dec_digits = DEFAULT_INCH_DIGITS
        upper = line.upper()
        m = _FORMAT_RE.search(upper)
        if m:
            int_digits = len(m.group(1))
            dec_digits = len(m.group(2))
            if int_digits:
                self.int_digits = int_digits
            if dec_digits:
                self.dec_digits = dec_digits
        z = _ZERO_MODE_RE.search(upper)
        if z:
            self.zero_mode = z.group(1)[0]

    def _coord_value(self, text: str) -> float:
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

    def _coordinates(self, line: str) -> None:
        if self.rout_mode:
            self.rout_skipped += 1
            return
        upper = line.upper()
        pairs = _COORD_RE.findall(line)
        if not pairs:
            return
        # 按 X 起点把坐标切成 "点"：X..Y..G85X..Y.. 会得到两个点
        points: list[dict[str, float]] = []
        cur: dict[str, float] = {}
        for letter, value in pairs:
            up = letter.upper()
            if up == "X" and "X" in cur and "Y" in cur:
                points.append(cur)
                cur = {}
            cur[up] = self._coord_value(value)
        if cur:
            points.append(cur)

        if "G85" in upper and len(points) >= 2:
            start = self._resolve(points[0])
            end = self._resolve(points[1], start)
            self._emit(start[0], start[1])
            self._emit(end[0], end[1])
            self.slot_count += 1
            self.last_x, self.last_y = end
            return

        for point in points:
            x, y = self._resolve(point)
            self._emit(x, y)
            self.last_x, self.last_y = x, y

    def _resolve(
        self,
        point: dict[str, float],
        previous: tuple[float, float] | None = None,
    ) -> tuple[float, float]:
        """把一条坐标补全成绝对坐标：省略的轴沿用基点（槽孔第二点用第一点）。"""
        base_x, base_y = previous if previous is not None else (self.last_x, self.last_y)
        if self.absolute:
            return point.get("X", base_x), point.get("Y", base_y)
        return base_x + point.get("X", 0.0), base_y + point.get("Y", 0.0)

    def _emit(self, x: float, y: float) -> None:
        if self.current_tool is None:
            self.warn("出现坐标但尚未选择刀具，该孔已跳过")
            return
        diameter = self.tools.get(self.current_tool)
        if diameter is None:
            self.warn(f"刀具 T{self.current_tool:02d} 没有定义直径，该孔已跳过")
            return
        self.drill.holes.append(
            Hole(
                x=round(x, 4),
                y=round(y, 4),
                diameter=round(diameter, 4),
                plated=self.plated,
                tool=f"T{self.current_tool:02d}",
            )
        )


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def parse_excellon(text: str, plated: bool, source: str = "") -> DrillFile:
    """解析一份 Excellon 文本，返回孔事实（坐标单位 mm）。"""
    parser = _ExcellonParser(plated=plated, source=source)
    return parser.parse(text)


def _plated_from(name: str, text: str) -> bool:
    """先按文件名判断镀覆类型，再看文件里的 ;TYPE= 注释。"""
    upper_name = name.upper()
    if "NPTH" in upper_name:
        return False
    if "PTH" in upper_name or "VIA" in upper_name:
        return True
    m = re.search(r"TYPE\s*=\s*(NON[_-]?PLATED|PLATED)", text.upper())
    if m:
        return m.group(1) == "PLATED"
    return True


_SPAN_PAIR = re.compile(r"(?:L)?(\d{1,2})\s*[-_~to]+\s*(?:L)?(\d{1,2})", re.I)
_THROUGH_HINTS = ("THROUGH", "THRU", "PTH_THROUGH", "VIA_THROUGH")


def classify_span(name: str) -> tuple[tuple[int, int] | None, bool]:
    """从钻孔文件名推断孔的层跨度。

    返回 (span, known)：
    - 通孔 -> (None, True)：按定义连通全部铜层，跨度可证明；
    - 盲埋孔（文件名带层对，如 1-2 / L1-L4）-> ((a, b), True)；
    - 认不出来 -> (None, False)：跨度未知，调用方应登记不可判。
    """
    upper = Path(name).name.upper()
    match = _SPAN_PAIR.search(upper)
    if match:
        a, b = int(match.group(1)), int(match.group(2))
        if a >= 1 and b >= a and b - a <= 32:
            return (a - 1, b - 1), True
    if any(hint in upper for hint in _THROUGH_HINTS):
        return None, True
    return None, False


def load_drills_zip(path: str | Path) -> list[DrillFile]:
    """解析压缩包里的全部钻孔文件，按文件名排序返回。

    约定：Drill_PTH_Through.DRL -> plated=True；
          Drill_NPTH_Through.DRL -> plated=False；
          Drill_PTH_Through_Via.DRL -> plated=True。
    """
    p = Path(path)
    out: list[DrillFile] = []
    with ZipFile(p) as zf:
        infos = sorted(zf.infolist(), key=lambda i: i.filename)
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename
            if Path(name).suffix.lower() not in DRILL_SUFFIXES:
                continue
            text = zf.read(name).decode("utf-8", errors="replace")
            drill = parse_excellon(text, plated=_plated_from(name, text), source=f"{p.name}/{name}")
            span, known = classify_span(name)
            drill.span = span
            drill.span_known = known
            out.append(drill)
    return out