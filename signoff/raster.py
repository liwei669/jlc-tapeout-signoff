"""把 Gerber/钻孔栅格化，反推 artwork 的真实连通性。

为什么不用几何布尔运算：Gerber 的圆弧、多边形填充、正负极性叠加用精确布尔很容易出错，
而且我们只需要"连没连"，0.05mm 栅格 + 连通域 + 钻孔并查集在 2/4/6 层板上足够快、足够稳。

核心流程：
1. 把每层铜（top/bottom/inner*）按 0.05mm 栅格画成二值图（PIL 负责画圆/矩形/多边形/粗线）。
2. 逐层做连通域标记（行游程 + 并查集，不依赖 scipy）。
3. 通孔/过孔把不同层的连通域并起来（非金属化孔不并）。
4. 每个焊盘在对应层上采样，得到它落在哪个铜连通域 -> "artwork 物理网络"。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import math
import os
from collections import Counter

import numpy as np
from PIL import Image, ImageDraw

from .models import (
    TOP,
    BOTTOM,
    THROUGH,
    UNKNOWN,
    Draw,
    DrillFile,
    Flash,
    GerberImage,
    Hole,
    NetGraph,
    Pad,
    PadTable,
    Region,
)

COPPER_LAYER_ORDER = ["top", "inner1", "inner2", "inner3", "inner4", "inner5", "inner6", "bottom"]


@dataclass
class RasterConfig:
    resolution_mm: float = 0.05
    margin_mm: float = 0.5
    # 焊盘采样半径（mm）；0 表示按焊盘尺寸自动估算
    pad_sample_radius_mm: float = 0.0
    # 栅格像素上限：超过就按面积等比放粗分辨率，并在报告里声明（防止超大板 OOM）
    max_pixels: int = 8_000_000
    # 0=自动（大板按层并行）、1=强制串行、N=指定进程数
    workers: int = 0
    # 是否把 G36/G37 铺铜区域画进铜栅格。
    # 默认 False：铺铜走"虚拟节点 + 网络归属"，避免重叠/负片写法导致假短路。
    # 开启后连通性由几何决定（绘制顺序已按 sequence 保真），用于验证铺铜是否真的连通。
    include_regions: bool = False
    # 平面层识别阈值（实验性，默认关闭）。
    # 实测 8 层板各内层铜占比 0.68–0.89，按比例排除会把真实信号层一起删掉，
    # 反而制造大量假开路；负片平面语义需要更完整的建模，暂不作为默认路径。
    plane_fraction: float = 0.0


@dataclass
class Transform:
    min_x: float
    min_y: float
    res: float
    width: int
    height: int

    def to_px(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.min_x) / self.res, (self.height - 1) - (y - self.min_y) / self.res)

    def bbox_px(self, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
        a = self.to_px(x0, y1)
        b = self.to_px(x1, y0)
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


@dataclass
class LayerRaster:
    layer: str
    mask: np.ndarray
    labels: np.ndarray
    transform: Transform
    region_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ArtworkConnectivity:
    pads: PadTable
    pad_node: dict[tuple[str, str], int] = field(default_factory=dict)
    node_pads: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    node_label: dict[int, str] = field(default_factory=dict)
    layer_regions: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    masks: dict[str, np.ndarray] = field(default_factory=dict)
    labels: dict[str, np.ndarray] = field(default_factory=dict)
    transform: Transform | None = None
    # 只用于采样、不参与网络比对的点（IPC-356 里的过孔测试点）
    sampling_only: set = field(default_factory=set)
    # 每个焊盘在 artwork 上落到的节点（可能有多个：说明这个焊盘自己被拉开了）
    pad_nodes: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    # 焊盘铜面积覆盖率（0~1）与铜中心相对焊盘中心的偏移（mm）
    pad_coverage: dict[tuple[str, str], float] = field(default_factory=dict)
    # 区域绘制焊盘（没有自己的闪光、铜靠 G36/G37 轮廓画出来）：覆盖率按铜像素算
    pad_region_drawn: set[tuple[str, str]] = field(default_factory=set)
    pad_offset: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    pad_offset_layer: dict[tuple[str, str], str] = field(default_factory=dict)
    pad_layer_geometry: dict[tuple[str, str], dict[str, tuple[float, float, float]]] = field(default_factory=dict)
    # 整个焊盘坐在铺铜里、靠铺铜归属连通（没有独立走线）
    pad_pour: set = field(default_factory=set)
    # 铺铜区域列表：{"layer": 层名, "net": 归属网络, "region": 多边形}
    # 用于判断"焊盘落在铺铜隔离孔里、但四周被同网络铺铜包围"的直连/花焊盘情形
    pours: list[dict] = field(default_factory=list)

    def graph(self, source: str = "artwork") -> NetGraph:
        nets: dict[str, set[tuple[str, str]]] = {}
        for node, pins in self.node_pads.items():
            name = self.node_label.get(node) or f"$NODE{node}"
            kept = {p for p in pins if p not in self.sampling_only}
            if kept:
                nets.setdefault(name, set()).update(kept)
        return NetGraph(nets={k: frozenset(v) for k, v in nets.items()}, source=source)


# ---------------------------------------------------------------------------
# 画图
# ---------------------------------------------------------------------------

def _rotated_rect(x: float, y: float, w: float, h: float, rot_deg: float) -> list[tuple[float, float]]:
    a = np.deg2rad(rot_deg)
    ca, sa = float(np.cos(a)), float(np.sin(a))
    pts = []
    for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
        pts.append((x + dx * ca - dy * sa, y + dx * sa + dy * ca))
    return pts


def _regular_polygon(x: float, y: float, d: float, vertices: int, rot_deg: float) -> list[tuple[float, float]]:
    n = max(3, int(vertices or 3))
    r = d / 2.0
    base = np.deg2rad(rot_deg)
    return [
        (x + r * float(np.cos(base + 2 * np.pi * i / n)), y + r * float(np.sin(base + 2 * np.pi * i / n)))
        for i in range(n)
    ]


def _draw_feature(draw: ImageDraw.ImageDraw, tr: Transform, feat, value: int) -> None:
    if isinstance(feat, Flash):
        if feat.shape == "circle":
            x0, y0, x1, y1 = tr.bbox_px(feat.x - feat.w / 2, feat.y - feat.h / 2, feat.x + feat.w / 2, feat.y + feat.h / 2)
            draw.ellipse((x0, y0, x1, y1), fill=value)
        elif feat.shape == "rect":
            pts = [tr.to_px(px, py) for px, py in _rotated_rect(feat.x, feat.y, feat.w, feat.h, feat.rotation)]
            draw.polygon(pts, fill=value)
        elif feat.shape == "obround":
            # 长圆：两端圆 + 中间矩形（按长边方向近似）
            if feat.w >= feat.h:
                r = feat.h / 2
                a, b, c, e = tr.bbox_px(
                    feat.x - feat.w / 2 + r, feat.y - r, feat.x + feat.w / 2 - r, feat.y + r
                )
                draw.rectangle((a, b, c, e), fill=value)
                for cx in (feat.x - feat.w / 2 + r, feat.x + feat.w / 2 - r):
                    a, b, c, e = tr.bbox_px(cx - r, feat.y - r, cx + r, feat.y + r)
                    draw.ellipse((a, b, c, e), fill=value)
            else:
                r = feat.w / 2
                a, b, c, e = tr.bbox_px(
                    feat.x - r, feat.y - feat.h / 2 + r, feat.x + r, feat.y + feat.h / 2 - r
                )
                draw.rectangle((a, b, c, e), fill=value)
                for cy in (feat.y - feat.h / 2 + r, feat.y + feat.h / 2 - r):
                    a, b, c, e = tr.bbox_px(feat.x - r, cy - r, feat.x + r, cy + r)
                    draw.ellipse((a, b, c, e), fill=value)
        else:  # polygon / 未知按外接圆
            pts = [tr.to_px(px, py) for px, py in _regular_polygon(feat.x, feat.y, max(feat.w, feat.h), 8, feat.rotation)]
            draw.polygon(pts, fill=value)
        return

    if isinstance(feat, Draw):
        p0 = tr.to_px(feat.x1, feat.y1)
        p1 = tr.to_px(feat.x2, feat.y2)
        wpx = max(1, int(round(feat.width / tr.res)))
        draw.line((p0[0], p0[1], p1[0], p1[1]), fill=value, width=wpx)
        r = feat.width / 2
        for cx, cy in ((feat.x1, feat.y1), (feat.x2, feat.y2)):
            a, b, c, d = tr.bbox_px(cx - r, cy - r, cx + r, cy + r)
            draw.ellipse((a, b, c, d), fill=value)
        return

    if isinstance(feat, Region):
        pts = [tr.to_px(px, py) for px, py in feat.points]
        if len(pts) >= 3:
            draw.polygon(pts, fill=value)
            # 挖空按相反极性扣掉：铺铜给焊盘留的隔离带
            for hole in getattr(feat, "holes", ()) or ():
                if len(hole) < 3:
                    continue
                hpts = [tr.to_px(px, py) for px, py in hole]
                draw.polygon(hpts, fill=0 if value else 255)
        return


def rasterize(image: GerberImage, tr: Transform, *, include_regions: bool = True) -> tuple[np.ndarray, list[str]]:
    img = Image.new("L", (tr.width, tr.height), 0)
    d = ImageDraw.Draw(img)
    warnings: list[str] = list(image.warnings)
    # 必须按文件顺序画：铺铜（LPD）之后出现的挖空（LPC）要能把铜扣掉；
    # 按类型分组画会让所有挖空先/后于铺铜生效，隔离带被填实 → 假短路。
    sequence = list(getattr(image, "sequence", []) or [])
    typed = list(image.flashes) + list(image.draws) + list(image.regions)
    if sequence:
        # sequence 记录解析时的文件顺序；变异/编辑会直接改 typed 列表（删、增、换对象），
        # 这里按对象身份对齐：sequence 里已被删掉的图元不再绘制，新增的补到最后。
        typed_ids = {id(f) for f in typed}
        seq_ids = {id(f) for f in sequence}
        feats = [f for f in sequence if id(f) in typed_ids] + [f for f in typed if id(f) not in seq_ids]
    else:
        feats = typed
    for feat in feats:
        if not include_regions and isinstance(feat, Region):
            continue
        _draw_feature(d, tr, feat, 255 if feat.dark else 0)
    return np.asarray(img, dtype=np.uint8) > 127, warnings


# ---------------------------------------------------------------------------
# 连通域（行游程 + 并查集）
# ---------------------------------------------------------------------------

class _UnionFind:
    def __init__(self) -> None:
        self.parent: list[int] = []

    def add(self) -> int:
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def label_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """8 邻域连通域标记。返回 (labels, 连通域个数)，labels 中 0 为背景。"""
    h, w = mask.shape
    out = np.zeros((h, w), dtype=np.int32)
    if not mask.any():
        return out, 0
    uf = _UnionFind()
    prev_runs: list[tuple[int, int, int]] = []  # (start, end_exclusive, temp_label)
    for y in range(h):
        row = mask[y]
        if not row.any():
            prev_runs = []
            continue
        padded = np.empty(w + 2, dtype=np.int8)
        padded[0] = 0
        padded[-1] = 0
        padded[1:-1] = row.astype(np.int8)
        diff = np.diff(padded)
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1)
        cur_runs: list[tuple[int, int, int]] = []
        for s, e in zip(starts.tolist(), ends.tolist()):
            lbl = uf.add()
            cur_runs.append((s, e, lbl))
        # 与上一行重叠（8 邻域：区间 [s-1, e+1) 相交）
        i = j = 0
        while i < len(cur_runs) and j < len(prev_runs):
            cs, ce, cl = cur_runs[i]
            ps, pe, pl = prev_runs[j]
            if cs < pe + 1 and ps < ce + 1:
                uf.union(cl, pl)
            if ce < pe:
                i += 1
            else:
                j += 1
        prev_runs = cur_runs
        for s, e, lbl in cur_runs:
            out[y, s:e] = lbl + 1  # 0 留给背景
    # 压缩标签：先求每个临时标签的根，再按根分配连续 id
    unique = np.unique(out)
    max_id = int(unique.max())
    root_map = np.zeros(max_id + 1, dtype=np.int32)
    for u in unique:
        if u:
            root_map[u] = uf.find(int(u) - 1) + 1
    mapping = np.zeros(max_id + 1, dtype=np.int32)
    next_id = 0
    for u in unique:
        if not u:
            continue
        root = int(root_map[u])
        if mapping[root] == 0:
            next_id += 1
            mapping[root] = next_id
    return mapping[root_map[out]], next_id


def _sample_label(labels: np.ndarray, tr: Transform, x: float, y: float, radius_mm: float) -> int:
    """在 (x,y) 周围采样，返回出现次数最多的非零标签；没有铜返回 0。"""
    px, py = tr.to_px(x, y)
    rpx = max(1, int(round(radius_mm / tr.res)))
    cx, cy = int(round(px)), int(round(py))
    x0, x1 = max(0, cx - rpx), min(tr.width, cx + rpx + 1)
    y0, y1 = max(0, cy - rpx), min(tr.height, cy + rpx + 1)
    if x0 >= x1 or y0 >= y1:
        return 0
    window = labels[y0:y1, x0:x1].ravel()
    window = window[window > 0]
    if window.size == 0:
        return 0
    # 窗口只有几像素见方，bincount 比 unique+argmax 快一档（实测 5 万次采样省约 1 秒）
    counts = np.bincount(window)
    return int(np.argmax(counts))


# ---------------------------------------------------------------------------
# 连通性主流程
# ---------------------------------------------------------------------------

def _copper_images(images: dict[str, GerberImage]) -> dict[str, GerberImage]:
    out = {k: v for k, v in images.items() if k in COPPER_LAYER_ORDER}
    if TOP not in out or BOTTOM not in out:
        raise ValueError(f"缺少 top/bottom 铜层，实际层：{sorted(images)}")
    return out


def _board_bounds(images: dict[str, GerberImage], drills: list[DrillFile], pads: PadTable) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for img in images.values():
        b = img.bounds()
        if b:
            xs.extend((b[0], b[2]))
            ys.extend((b[1], b[3]))
    for d in drills:
        for h in d.holes:
            xs.append(h.x)
            ys.append(h.y)
    for p in pads.pads:
        xs.extend((p.x - p.w / 2, p.x + p.w / 2))
        ys.extend((p.y - p.h / 2, p.y + p.h / 2))
    if not xs or not ys:
        raise ValueError("无法确定板框：没有铜/钻孔/焊盘几何")
    return min(xs), min(ys), max(xs), max(ys)


def _pad_layer_geometry(
    rasters: dict[str, LayerRaster],
    tr: Transform,
    pad: Pad,
    layers: list[str],
) -> list[tuple[str, float, float, float]]:
    """逐层算焊盘占位区域内的铜覆盖率与铜中心偏移（mm）。

    覆盖率能抓住"焊盘漏画/只画了一半"；偏移能抓住"某一层对位偏了"——
    这两种缺陷不改变网络连通性，但对焊接是致命的。必须逐层算：
    多层焊盘（插件/过孔）如果只看合并后的铜，单层偏移会被另一层盖住。
    """
    if not pad.w or not pad.h:
        return []
    half = max(pad.w, pad.h) / 2.0
    x0, y0, x1, y1 = tr.bbox_px(pad.x - half, pad.y - half, pad.x + half, pad.y + half)
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(tr.width, x1), min(tr.height, y1)
    if x1 <= x0 or y1 <= y0:
        return []
    img = Image.new("L", (x1 - x0, y1 - y0), 0)
    draw = ImageDraw.Draw(img)
    if abs(pad.w - pad.h) <= 1e-6:
        cx, cy = tr.to_px(pad.x, pad.y)
        r = (pad.w / 2.0) / tr.res
        draw.ellipse((cx - x0 - r, cy - y0 - r, cx - x0 + r, cy - y0 + r), fill=1)
    else:
        pts = [tr.to_px(px, py) for px, py in _rotated_rect(pad.x, pad.y, pad.w, pad.h, pad.rotation)]
        draw.polygon([(px - x0, py - y0) for px, py in pts], fill=1)
    pad_mask = np.array(img, dtype=bool)
    total = int(pad_mask.sum())
    if total == 0:
        return []
    cx_px, cy_px = tr.to_px(pad.x, pad.y)
    out: list[tuple[str, float, float, float]] = []
    for name in layers:
        copper = rasters[name].mask[y0:y1, x0:x1].astype(bool)
        both = pad_mask & copper
        cover = float(both.sum()) / total
        if both.any():
            ys, xs = np.nonzero(both)
            dx = (float(xs.mean()) + x0 - cx_px) * tr.res
            dy = (float(ys.mean()) + y0 - cy_px) * tr.res
        else:
            dx = dy = 0.0
        out.append((name, cover, dx, dy))
    return out


@lru_cache(maxsize=16384)
def _ring_bounds_cached(ring: tuple[tuple[float, float], ...]) -> tuple[float, float, float, float]:
    """轮廓包围盒（缓存）；4 层板上"点在不在铺铜里"会调用几百万次。"""
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


# 归一化后的轮廓缓存：id(ring) -> (ring 本身, 元组化轮廓, 包围盒)。
# value 里保留 ring 的强引用，避免对象被回收后 id 复用导致取到别的轮廓的包围盒。
# 实测 4 层大板会被调用几百万次，每次现场 tuple 化会吃掉几十秒。
_RING_CACHE: dict[int, tuple[object, tuple[tuple[float, float], ...], tuple[float, float, float, float]]] = {}


def _ring_box(ring) -> tuple[tuple[tuple[float, float], ...], tuple[float, float, float, float]]:
    """把轮廓归一成可哈希元组并返回包围盒（带 id 级缓存）。"""
    key = id(ring)
    hit = _RING_CACHE.get(key)
    if hit is not None and hit[0] is ring:
        return hit[1], hit[2]
    if isinstance(ring, tuple) and (not ring or isinstance(ring[0], tuple)):
        normalized = ring
    else:
        normalized = tuple(tuple(point) for point in ring)
    bounds = _ring_bounds_cached(normalized)
    if len(_RING_CACHE) > 20000:
        _RING_CACHE.clear()
    _RING_CACHE[key] = (ring, normalized, bounds)
    return normalized, bounds


def _point_in_ring(pt: tuple[float, float], ring) -> bool:
    """射线法：点是否在多边形轮廓内。"""
    if len(ring) < 3:
        return False
    normalized, (x0, y0, x1, y1) = _ring_box(ring)
    x, y = pt
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    inside = False
    n = len(normalized)
    for i in range(n):
        ax, ay = normalized[i]
        bx, by = normalized[(i + 1) % n]
        if (ay > y) != (by > y):
            xin = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < xin:
                inside = not inside
    return inside


def _point_in_region(x: float, y: float, region: Region) -> bool:
    """点是否落在区域里（外轮廓内且不在挖空里）。"""
    if not _point_in_ring((x, y), region.points):
        return False
    for hole in getattr(region, "holes", ()) or ():
        if len(hole) >= 3 and _point_in_ring((x, y), hole):
            return False
    return True


def _is_unknown_net(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in {"", "nc", "n/c", "no_connect", "no-connect", "unnamed", "unknown"}


def _pad_overlaps_region(pad: Pad, region: Region, resolution: float) -> bool:
    """焊盘是否与该区域有实际重叠（中心 + 四周采样点，容忍较小的中心偏移）。"""
    step = max(resolution, 0.05)
    dx = min(step, (pad.w or 0.0) * 0.4)
    dy = min(step, (pad.h or 0.0) * 0.4)
    points = [(pad.x, pad.y), (pad.x + dx, pad.y), (pad.x - dx, pad.y), (pad.x, pad.y + dy), (pad.x, pad.y - dy)]
    return any(_point_in_region(x, y, region) for x, y in points)


class _FlashIndex:
    """按固定网格索引一层的焊盘闪光。

    为什么要索引：线性扫描是 O(焊盘数 × 闪光数)。实测 4 层板（154 个焊盘、每层 4000+
    个闪光、按 IPC 展开 4320 个采样点）要 41 秒，几乎全耗在"每个焊盘扫一遍全部闪光"上。
    按 1mm 网格分桶后，每次只查 3×3 邻格，耗时降到百毫秒级。
    """

    __slots__ = ("cell", "buckets")

    def __init__(self, image: GerberImage, cell: float = 1.0) -> None:
        self.cell = cell
        self.buckets: dict[tuple[int, int], list[Flash]] = {}
        for flash in image.flashes or ():
            if not getattr(flash, "dark", True):
                continue
            key = (int(math.floor(flash.x / cell)), int(math.floor(flash.y / cell)))
            self.buckets.setdefault(key, []).append(flash)

    def candidates(self, x: float, y: float, radius: float):
        reach = max(1, int(math.ceil(radius / self.cell)))
        cx = int(math.floor(x / self.cell))
        cy = int(math.floor(y / self.cell))
        for dx in range(-reach, reach + 1):
            for dy in range(-reach, reach + 1):
                bucket = self.buckets.get((cx + dx, cy + dy))
                if bucket:
                    for flash in bucket:
                        yield flash

    def nearest(self, x: float, y: float, radius: float):
        """返回半径内"面积最大、其次距离最近"的闪光；没有则 None。

        面积优先是为了避开散热孔/过孔小闪光：同一位置既有大焊盘闪光又有小孔闪光时，
        要认焊盘那个，否则覆盖率会被算成几十分之一。
        """
        best = None
        best_key = None
        for flash in self.candidates(x, y, radius):
            d = math.hypot(flash.x - x, flash.y - y)
            if d > radius:
                continue
            area = (flash.w or 0.0) * (flash.h or 0.0)
            key = (area, -d)
            if best_key is None or key > best_key:
                best, best_key = flash, key
        return best

    def closest(self, x: float, y: float, radius: float):
        """返回半径内距离最近的闪光（同距离时取面积大的），用于"坐标对位"判定。"""
        best = None
        best_key = None
        for flash in self.candidates(x, y, radius):
            d = math.hypot(flash.x - x, flash.y - y)
            if d > radius:
                continue
            area = (flash.w or 0.0) * (flash.h or 0.0)
            # 距离优先（保留 1e-6 精度），同位置叠着的大小闪光取大的那个
            key = (round(d, 6), -area)
            if best_key is None or key < best_key:
                best, best_key = flash, key
        return best


def _pad_sample_points(pad: Pad, hole_mm: float = 0.0) -> list[tuple[float, float]]:
    """焊盘采样点：中心 + （带孔大焊盘时的）焊盘内环 8 点。

    反馈实证 RA6E2 U1.2 这类带孔多边形焊盘：中心就是孔，只采中心必然判"没有铜"，
    环上的铜却是完整的。只有"孔径 + 0.2mm 还塞得进焊盘短边"时才加环点，
    避免小焊盘把邻居的铜采进来。
    """
    points = [(pad.x, pad.y)]
    w = pad.w or 0.0
    h = pad.h or 0.0
    if w <= 0 or h <= 0:
        return points
    short = min(w, h)
    if hole_mm <= 0 or short <= hole_mm + 0.2:
        return points
    radius = min(max(hole_mm / 2.0 + 0.08, 0.25 * short), 0.45 * short)
    for index in range(8):
        angle = math.pi * 2 * index / 8
        points.append((pad.x + radius * math.cos(angle), pad.y + radius * math.sin(angle)))
    return points


def _pad_has_flash(pad: Pad, layers: list[str], indexes: dict[str, "_FlashIndex"]) -> bool:
    """这个焊盘在它的层上有没有"自己的"焊盘闪光（D03）。"""
    tol = max(0.3, 0.6 * min(pad.w or 0.0, pad.h or 0.0))
    for name in layers:
        index = indexes.get(name)
        if index is not None and index.nearest(pad.x, pad.y, tol) is not None:
            return True
    return False


def _pad_raster_coverage(
    labels_by_layer: dict[str, "np.ndarray"],
    tr: "Transform",
    pad: Pad,
    layers: list[str],
    hole_mm: float = 0.0,
) -> float:
    """用栅格里的铜像素算焊盘区域的覆盖率（扣除孔内区域）。

    区域绘制的焊盘没有闪光，"覆盖率 = 闪光面积 / 焊盘面积"不适用；
    这里直接看焊盘包围盒里有多少像素是铜。孔内的像素不计入分母，
    否则带孔焊盘永远只能到 60%~80%。
    """
    w = pad.w or 0.0
    h = pad.h or 0.0
    if w <= 0 or h <= 0 or not layers:
        return 0.0
    step = max(tr.res, min(w, h) / 9.0)
    xs = []
    x = pad.x - w / 2.0 + step / 2.0
    while x < pad.x + w / 2.0:
        xs.append(x)
        x += step
    ys = []
    y = pad.y - h / 2.0 + step / 2.0
    while y < pad.y + h / 2.0:
        ys.append(y)
        y += step
    total = 0
    copper = 0
    hole_r = hole_mm / 2.0 if hole_mm > 0 else 0.0
    polygon = getattr(pad, "polygon", ()) or ()

    def inside_polygon(px_mm: float, py_mm: float) -> bool:
        inside = False
        count = len(polygon)
        for index in range(count):
            x1, y1 = polygon[index]
            x2, y2 = polygon[(index + 1) % count]
            if (y1 > py_mm) != (y2 > py_mm):
                x_cross = x1 + (py_mm - y1) * (x2 - x1) / (y2 - y1)
                if x_cross >= px_mm:
                    inside = not inside
        return inside

    for name in layers:
        labels = labels_by_layer.get(name)
        if labels is None:
            continue
        for px_mm in xs:
            for py_mm in ys:
                if hole_r and math.hypot(px_mm - pad.x, py_mm - pad.y) <= hole_r:
                    continue
                if polygon and not inside_polygon(px_mm, py_mm):
                    continue
                total += 1
                col, row = tr.to_px(px_mm, py_mm)
                cx, cy = int(round(col)), int(round(row))
                if 0 <= cy < labels.shape[0] and 0 <= cx < labels.shape[1] and labels[cy, cx] > 0:
                    copper += 1
    return (copper / total) if total else 0.0


def _pad_flash_geometry(
    images: dict[str, GerberImage],
    pad: Pad,
    layers: list[str],
    indexes: dict[str, _FlashIndex] | None = None,
) -> list[tuple[str, float, float, float]]:
    """按"最近焊盘闪光"衡量覆盖与偏移，返回 [(层, 覆盖率, dx_mm, dy_mm)]。

    只认闪光（D03 画出来的焊盘），不认走线/铺铜：走线经过焊盘中心并不代表
    焊盘被正确画出，真正能证明"这个焊盘在图纸上存在"的是闪光本身。
    """
    out: list[tuple[str, float, float, float]] = []
    # 搜索半径：要容得下"整层对位偏差"（实测 0.2mm 量级），又不能大到把相邻焊盘的
    # 闪光认成自己的（0.5mm 间距的 QFN 上会直接把偏移算成半脚距）。
    tol = max(0.3, 0.6 * min(pad.w or 0.0, pad.h or 0.0))
    for name in layers:
        if indexes is not None:
            index = indexes.get(name)
            best = index.nearest(pad.x, pad.y, tol) if index is not None else None
        else:
            image = images.get(name)
            if image is None:
                continue
            best = None
            best_key = None
            for flash in image.flashes:
                if not flash.dark:
                    continue
                d = math.hypot(flash.x - pad.x, flash.y - pad.y)
                if d > tol:
                    continue
                area = (flash.w or 0.0) * (flash.h or 0.0)
                key = (area, -d)
                if best_key is None or key > best_key:
                    best, best_key = flash, key
        if best is None:
            # 该层连一个接近的闪光都没有：记 0 覆盖率，让"漏画焊盘"能被判出来
            out.append((name, 0.0, 0.0, 0.0))
            continue
        area_pad = (pad.w or 0.0) * (pad.h or 0.0)
        area_flash = (best.w or 0.0) * (best.h or 0.0)
        cover = 1.0 if area_pad <= 0 else (min(1.0, area_flash / area_pad) if area_flash else 0.0)
        out.append((name, cover, best.x - pad.x, best.y - pad.y))
    return out


def _aggregate_pad_geometry(pad: Pad, details: list[tuple[str, float, float, float]]) -> tuple[float, tuple[str, float, float, float]]:
    """把逐层几何汇总成"这个焊盘的覆盖率与最大偏移"。

    通孔焊盘只在顶层/底层出焊盘闪光，内层靠孔与走线连接，内层没有闪光不算漏画，
    所以取外层的最大值；贴片焊盘只在自己的层上出闪光，取最小值抓漏画/局部断颈。
    返回 (覆盖率, 偏移最大的那一层明细)。
    """
    outer = [item for item in details if item[0] in (TOP, BOTTOM)]
    considered = outer or details
    if (pad.side or "").lower() == THROUGH or not outer:
        cover = max(item[1] for item in considered)
    else:
        cover = min(item[1] for item in considered)
    worst = max(considered, key=lambda item: (item[2] * item[2] + item[3] * item[3]) ** 0.5)
    return cover, worst


def _pour_membership(
    regions: list[tuple[int, Region]],
    points: list[tuple[float, float]],
    tr: Transform,
) -> list[list[int]]:
    """批量判定"每个点落在哪些铺铜里"，返回与 points 等长的 pid 列表。

    为什么要栅格化：铺铜是超大多边形（实测 8 层板上单个轮廓 3.6 万个顶点），
    逐点做几何射线法需要 O(点 × 铺铜 × 顶点)，8 层板要几分钟。
    这里对每块铺铜只在它自己的包围盒里画一次位图，再查落在包围盒内的点；
    总代价降到 O(铺铜数 × 自身面积)，并且保留"同一位置可能属于多块铺铜"的语义
    （只存单一像素值会丢掉重叠信息，实测会让 CH224K 的 VBUS 误判成开路）。
    """
    hits: list[list[int]] = [[] for _ in points]
    if not regions or not points:
        return hits
    res = tr.res
    px = [tr.to_px(x, y) for x, y in points]
    for pid, region in regions:
        xs = [p[0] for p in region.points]
        ys = [p[1] for p in region.points]
        if len(xs) < 3:
            continue
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        candidates = [
            index
            for index, (x, y) in enumerate(points)
            if x0 <= x <= x1 and y0 <= y <= y1
        ]
        if not candidates:
            continue
        width = max(1, int(np.ceil((x1 - x0) / res)) + 1)
        height = max(1, int(np.ceil((y1 - y0) / res)) + 1)
        img = Image.new("L", (width, height), 0)
        draw = ImageDraw.Draw(img)

        def local(px_mm: float, py_mm: float) -> tuple[float, float]:
            return ((px_mm - x0) / res, (y1 - py_mm) / res)

        draw.polygon([local(a, b) for a, b in region.points], fill=255)
        for hole in getattr(region, "holes", ()) or ():
            if len(hole) >= 3:
                draw.polygon([local(a, b) for a, b in hole], fill=0)
        mask = np.asarray(img, dtype=np.uint8) > 127
        for index in candidates:
            ix = int(round((points[index][0] - x0) / res))
            iy = int(round((y1 - points[index][1]) / res))
            if 0 <= ix < width and 0 <= iy < height and mask[iy, ix]:
                hits[index].append(pid)
    return hits


def _resolve_workers(cfg: "RasterConfig", copper: dict, order: list[str]) -> int:
    """决定是否按层并行。只对大板生效，避免小样本/单测反复付进程启动成本。"""
    if cfg.workers == 1:
        return 0
    env = os.environ.get("SIGNOFF_ARTWORK_WORKERS")
    if env is not None:
        try:
            requested = int(env)
        except ValueError:
            requested = 0
        if requested <= 1 or len(order) < 2:
            return 0
        return min(requested, len(order))
    if cfg.workers and cfg.workers > 1 and len(order) >= 2:
        return min(cfg.workers, len(order))
    if len(order) < 6:
        return 0
    features = sum(len(copper[name].flashes) + len(copper[name].draws) + len(copper[name].regions) for name in order)
    if features < 300_000:
        return 0
    cpus = os.cpu_count() or 1
    if cpus < 4:
        return 0
    return min(cpus, len(order))


def _rasterize_worker(job: tuple) -> tuple:
    """进程池任务：栅格化 + 连通域标记一层铜。只返回 labels，主进程据此还原 mask。"""
    image, transform, include_regions = job
    mask, warns = rasterize(image, transform, include_regions=include_regions)
    labels, count = label_components(mask)
    return labels, count, tuple(warns)


def build_connectivity(
    images: dict[str, GerberImage],
    drills: list[DrillFile],
    pads: PadTable,
    config: RasterConfig | None = None,
) -> ArtworkConnectivity:
    cfg = config or RasterConfig()
    copper = _copper_images(images)
    order = [name for name in COPPER_LAYER_ORDER if name in copper]
    min_x, min_y, max_x, max_y = _board_bounds(copper, drills, pads)
    min_x -= cfg.margin_mm
    min_y -= cfg.margin_mm
    res = cfg.resolution_mm
    width = int(np.ceil((max_x - min_x + 2 * cfg.margin_mm) / res)) + 1
    height = int(np.ceil((max_y - min_y + 2 * cfg.margin_mm) / res)) + 1
    coarsened = False
    # 安全阀：超大板（例如 8 层 300mm 见方）在 0.05mm 栅格下会到几千万像素，
    # 内存与耗时都不可接受。按面积等比放大栅格，保证像素数不超过上限，
    # 并在报告里显式声明（RASTER_RES_COARSENED），不静默改变精度。
    if cfg.max_pixels and width * height > cfg.max_pixels:
        scale = math.sqrt((width * height) / cfg.max_pixels)
        res = max(cfg.resolution_mm, math.ceil(cfg.resolution_mm * scale * 200) / 200)
        width = int(np.ceil((max_x - min_x + 2 * cfg.margin_mm) / res)) + 1
        height = int(np.ceil((max_y - min_y + 2 * cfg.margin_mm) / res)) + 1
        coarsened = True
    width = min(width, 20000)
    height = min(height, 20000)
    tr = Transform(min_x=min_x, min_y=min_y, res=res, width=width, height=height)

    result = ArtworkConnectivity(pads=pads)
    rasters: dict[str, LayerRaster] = {}
    pours: dict[str, list] = {}
    # 铺铜区域不直接进栅格：大块铺铜的隔离带/热焊盘在导出文件里写法各异，
    # 直接按多边形填色容易把本该隔离的网络连起来（假短路）。这里先把
    # 走线+焊盘画出来做几何连通性，铺铜再按"归属网络"单独合并。
    layer_results: dict[str, tuple] = {}
    workers = _resolve_workers(cfg, copper, order)
    if workers:
        try:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor

            jobs = [(copper[name], tr, False) for name in order]
            with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn")) as pool:
                for name, payload in zip(order, pool.map(_rasterize_worker, jobs)):
                    layer_results[name] = payload
        except Exception as exc:  # 进程池不可用时回退串行，判定结果保持一致
            layer_results = {}
            result.warnings.append(f"按层并行栅格化不可用，已回退串行（原因：{exc}）")
    if not layer_results:
        for name in order:
            mask, warns = rasterize(copper[name], tr, include_regions=cfg.include_regions)
            labels, count = label_components(mask)
            layer_results[name] = (labels, count, tuple(warns))
    for name in order:
        labels, count, warns = layer_results[name]
        mask = (labels > 0).astype(np.uint8)
        rasters[name] = LayerRaster(layer=name, mask=mask, labels=labels, transform=tr, region_count=count, warnings=list(warns))
        result.layer_regions[name] = count
        result.masks[name] = mask
        result.labels[name] = labels
        result.warnings.extend(f"{name}: {w}" for w in warns)
        pours[name] = [r for r in copper[name].regions if r.dark]
    result.transform = tr

    # 全局节点：每层标签加偏移
    offsets: dict[str, int] = {}
    total = 0
    for name in order:
        offsets[name] = total
        total += rasters[name].region_count + 1  # label 0 也占位，便于直接用 label 当索引
    uf = _UnionFind()
    for _ in range(total):
        uf.add()

    def node(layer: str, label: int) -> int:
        return offsets[layer] + label

    # 铺铜：按"它盖住的焊盘多数网络"归属，作为一个虚拟节点参与连通性。
    # 隔离带/热焊盘在导出文件里的写法随软件版本变化，按多边形填色容易假短路；
    # 按归属网络合并既能保住"同一网络靠铺铜连通"的事实，又不会把别的网络连进来。
    pour_regions: dict[str, list[tuple[int, Region]]] = {name: [] for name in order}
    for name in order:
        for region in pours[name]:
            pour_regions[name].append((uf.add(), region))

    # 一次性算出"每个焊盘的 5 个采样点（中心 + 四向偏移）落在哪些铺铜里"，
    # 与旧几何实现 _pad_overlaps_region 的口径一致，但把 O(焊盘 × 铺铜 × 顶点)
    # 的点判定降成 O(铺铜数 × 自身面积)。
    pad_layers_cache = [_pad_layers(pad, order) for pad in pads.pads]
    # 焊盘对应的孔径：带孔焊盘的中心是孔，采样要采到环上（反馈实证 RA6E2 U1.2）
    all_holes = [hole for drill in drills for hole in (drill.holes or ())]
    pad_hole_mm: dict[tuple[str, str], float] = {}
    for pad in pads.pads:
        # pads.json 自带孔径时优先用它：实测 RA6E2 的 1.14mm 孔不在 Excellon 档位里，
        # 只按钻孔匹配会让带孔焊盘退化成"无孔"，区域绘制判据直接失效。
        if getattr(pad, "hole_diameter", 0.0):
            pad_hole_mm[pad.key] = float(pad.hole_diameter)
            continue
        best = None
        # 匹配容差按焊盘尺寸放宽：孔在焊盘内但中心不重合（长圆形焊盘）也要能配上
        short_side = min(pad.w or 0.0, pad.h or 0.0)
        tolerance = max(0.25, 0.45 * short_side) if short_side else 0.25
        for hole in all_holes:
            if not getattr(hole, "plated", True):
                continue
            distance = math.hypot(hole.x - pad.x, hole.y - pad.y)
            if distance > tolerance:
                continue
            if best is None or distance < best[0]:
                best = (distance, hole.diameter)
        if best is not None:
            pad_hole_mm[pad.key] = best[1]
    step = max(tr.res, 0.05)
    pad_samples: list[list[tuple[float, float]]] = []
    for pad in pads.pads:
        dx = min(step, (pad.w or 0.0) * 0.4)
        dy = min(step, (pad.h or 0.0) * 0.4)
        pad_samples.append(
            [
                (pad.x, pad.y),
                (pad.x + dx, pad.y),
                (pad.x - dx, pad.y),
                (pad.x, pad.y + dy),
                (pad.x, pad.y - dy),
            ]
        )
    pad_order_index = {
        name: {pid: position for position, (pid, _) in enumerate(pour_regions[name])} for name in order
    }
    pad_pours: dict[str, list[list[int]]] = {name: [[] for _ in pads.pads] for name in order}
    pad_center_pours: dict[str, list[list[int]]] = {name: [[] for _ in pads.pads] for name in order}
    for name in order:
        if not pour_regions[name]:
            continue
        picked: list[tuple[int, list[tuple[float, float]]]] = []
        flat: list[tuple[float, float]] = []
        for index, layers in enumerate(pad_layers_cache):
            if name not in layers:
                continue
            picked.append((index, pad_samples[index]))
            flat.extend(pad_samples[index])
        if not flat:
            continue
        members = _pour_membership(pour_regions[name], flat, tr)
        cursor = 0
        for index, samples in picked:
            count = len(samples)
            chunks = members[cursor : cursor + count]
            cursor += count
            found = {pid for chunk in chunks for pid in chunk}
            pad_pours[name][index] = sorted(found, key=pad_order_index[name].get)
            pad_center_pours[name][index] = list(chunks[0])

    # 铺铜归属网络：只看焊盘中心落在铺铜里的情况（与旧实现一致）
    pour_net: dict[int, str | None] = {}
    votes: dict[int, list[str]] = {}
    for name in order:
        for index, center in enumerate(pad_center_pours[name]):
            pad = pads.pads[index]
            if not center or not pad.net or _is_unknown_net(pad.net):
                continue
            for pid in center:
                votes.setdefault(pid, []).append(pad.net)
    for pid, names in votes.items():
        # 归属选取必须与 hash 随机化无关：先比票数，票数相同再按网络名字典序取小，
        # 否则同一个包在不同进程里可能把同一块铺铜归到不同网络，判定结果就不稳定了。
        counts = Counter(names)
        pour_net[pid] = max(counts.items(), key=lambda item: (item[1], item[0]))[0]
    for name in order:
        for pid, _ in pour_regions[name]:
            pour_net.setdefault(pid, None)

    result.pours = [
        {"layer": name, "net": pour_net.get(pid), "region": region}
        for name in order
        for pid, region in pour_regions[name]
    ]

    # 通孔把各层连通域并起来；落在铺铜里的孔把铺铜节点也连上（同网络才连）
    hole_points = []
    for drill in drills:
        for h in drill.holes:
            if h.plated:
                hole_points.append((h.x, h.y))
    hole_pours_by_layer: dict[str, list[list[int]]] = {
        name: _pour_membership(pour_regions[name], hole_points, tr) for name in order
    }
    hole_index = 0
    for drill in drills:
        # 层跨度：None=通孔（连通全部铜层）；(a,b)=盲埋孔只连 a..b 层
        span = getattr(drill, "span", None)
        span_layers = order if span is None else [name for name in order[span[0] : span[1] + 1]]
        for h in drill.holes:
            if not h.plated:
                continue
            radius = max(tr.res, h.diameter / 4.0)
            hits = []
            for name in span_layers:
                lbl = _sample_label(rasters[name].labels, tr, h.x, h.y, radius)
                if lbl > 0:
                    hits.append(node(name, lbl))
            hole_pours = [pid for name in span_layers for pid in hole_pours_by_layer[name][hole_index]]
            hole_index += 1
            # None 表示这块铺铜没有归到明确网络（例如平面层只盖了无网络焊盘），
            # 不能拿它当异网络来阻止同网络孔合并；只按已知网络判断。
            known_nets = {pour_net.get(pid) for pid in hole_pours} - {None}
            if hole_pours and len(known_nets) <= 1:
                hits.extend(hole_pours)
            for other in hits[1:]:
                uf.union(hits[0], other)

    # 焊盘落在哪些层：只记录"落在哪个节点"，不在这里把多层并起来。
    # 层间导通只由金属化孔负责——这正是能抓住漏孔/孔偏的关键。
    flash_indexes = {name: _FlashIndex(copper[name]) for name in order}
    for pad_index, pad in enumerate(pads.pads):
        radius = cfg.pad_sample_radius_mm or max(0.08, min(pad.w, pad.h) / 4.0 if pad.w and pad.h else 0.08)
        layers = pad_layers_cache[pad_index]
        hole_mm = pad_hole_mm.get(pad.key, 0.0)
        sample_points = _pad_sample_points(pad, hole_mm)
        hits: list[int] = []
        for name in layers:
            lbl = 0
            # 中心优先；中心落在孔里（带孔焊盘）时再试环上的点
            for sample_x, sample_y in sample_points:
                lbl = _sample_label(rasters[name].labels, tr, sample_x, sample_y, radius)
                if lbl > 0:
                    break
            if lbl > 0:
                hits.append(node(name, lbl))
        # 铺铜归属：焊盘与本网络铺铜重叠时，物理上就是连在一起的（热焊盘/连接筋），
        # 把焊盘节点和铺铜节点并起来，否则同一网络的焊盘会被判成开路。
        pour_owner: int | None = None
        for name in layers:
            for pid in pad_pours[name][pad_index]:
                if pad.net and pour_net.get(pid) not in (None, pad.net):
                    continue
                pour_owner = pid
                break
            if pour_owner is not None:
                break
        if not hits:
            # 焊盘整个坐在铺铜里：归属该铺铜，不算"没有铜"
            if pour_owner is not None:
                hits = [pour_owner]
                result.pad_pour.add(pad.key)
            else:
                result.warnings.append(
                    f"焊盘 {pad.refdes}.{pad.pin}（{pad.net}）在 artwork 上没有采样到铜：{pad.x:.3f},{pad.y:.3f}"
                )
                continue
        elif pour_owner is not None:
            # 焊盘与本网络铺铜重叠：物理上连在一起（热焊盘/连接筋），并成一个节点
            for hit in hits:
                uf.union(hit, pour_owner)
            hits.append(pour_owner)
            result.pad_pour.add(pad.key)
        # 覆盖率与铜中心偏移：按"最近的焊盘闪光"衡量，抓漏焊盘、局部断颈、单层对位偏差
        details = _pad_flash_geometry(copper, pad, layers, flash_indexes)
        if details:
            result.pad_layer_geometry[pad.key] = {
                name: (round(cover, 3), round(dx, 3), round(dy, 3)) for name, cover, dx, dy in details
            }
            cover, worst = _aggregate_pad_geometry(pad, details)
            result.pad_coverage[pad.key] = round(cover, 3)
            result.pad_offset[pad.key] = (round(worst[2], 3), round(worst[3], 3))
            result.pad_offset_layer[pad.key] = worst[0]
        # 没有自己的闪光、但焊盘区域里确实有铜：这是"区域绘制焊盘"（G36/G37 画的大焊盘、
        # 带孔多边形焊盘），不能用闪光覆盖率判缺铜，也不能用最近闪光判偏移（那是别人的盘）。
        # 区域绘制焊盘：闪光覆盖率不足（没有自己的 D03 闪光，或者只匹配到邻座小闪光），
        # 但焊盘区域里确实有铜。只看"有没有任何闪光"会漏掉"邻座闪光被误认"的情况。
        flash_cover = _aggregate_pad_geometry(pad, details)[0] if details else 0.0
        if flash_cover < 0.75:
            raster_cover = _pad_raster_coverage(
                {name: rasters[name].labels for name in layers}, tr, pad, layers, hole_mm
            )
            # 判定为"区域绘制焊盘"要同时满足：够大或带孔（小焊盘的包围盒里可能有走线穿过，
            # 覆盖率会虚高），且铜像素占比够高。否则仍按缺闪光判缺陷。
            short_side = min(pad.w or 0.0, pad.h or 0.0)
            region_like = hole_mm > 0 or short_side >= 1.0
            if region_like and raster_cover >= 0.5:
                result.pad_region_drawn.add(pad.key)
                result.pad_coverage[pad.key] = round(raster_cover, 3)
                result.pad_offset[pad.key] = (0.0, 0.0)
                result.pad_offset_layer[pad.key] = layers[0] if layers else ""
                result.pad_layer_geometry[pad.key] = {
                    name: (round(raster_cover, 3), 0.0, 0.0) for name in layers
                }
        result.pad_nodes[pad.key] = hits
        gid = uf.find(hits[0])
        result.pad_node[pad.key] = gid
        result.node_pads.setdefault(gid, set()).add(pad.key)
        for gid2 in hits[1:]:
            result.node_pads.setdefault(uf.find(gid2), set()).add(pad.key)
        if (pad.refdes or "").upper().startswith("VIA"):
            result.sampling_only.add(pad.key)

    # 合并后重新归并节点（find 可能变化）
    merged: dict[int, set[tuple[str, str]]] = {}
    for pin, gids in result.pad_nodes.items():
        for gid in gids:
            merged.setdefault(uf.find(gid), set()).add(pin)
    result.node_pads = merged
    result.pad_node = {pin: uf.find(gids[0]) for pin, gids in result.pad_nodes.items()}
    result.pad_nodes = {pin: sorted({uf.find(g) for g in gids}) for pin, gids in result.pad_nodes.items()}

    # 给节点起一个人类可读的名字：该节点上焊盘的共同网络名，冲突则标 SHORT
    by_pin = pads.by_pin()
    for gid, pins in result.node_pads.items():
        names = {by_pin[p].net for p in pins if p in by_pin and by_pin[p].net}
        if len(names) == 1:
            result.node_label[gid] = next(iter(names))
        elif len(names) > 1:
            result.node_label[gid] = "SHORT(" + "+".join(sorted(names)) + ")"
        else:
            result.node_label[gid] = f"$NODE{gid}"

    if coarsened:
        result.warnings.append(
            f"板面积过大：栅格分辨率由 {cfg.resolution_mm:g}mm 放粗到 {tr.res:g}mm 以控制内存与耗时"
        )

    # ---- 诊断统计（不改判定）----
    # 1) 铺铜/平面层区域数量：G36 区域越多说明平面层表达越复杂
    region_counts = {name: len([r for r in copper[name].regions if r.dark]) for name in order}
    # 2) 每层最大铜岛占整层铜的比例：铺铜层通常很高，纯走线层很低
    largest_share: dict[str, float] = {}
    for name in order:
        labels = rasters[name].labels
        total = int(labels.sum() > 0) and int((labels > 0).sum())
        if not total:
            continue
        counts = np.bincount(labels.ravel())
        if len(counts) <= 1:
            continue
        largest_share[name] = round(float(counts[1:].max()) / total, 3)
    # 3) 孔跨网络采样：按"焊盘中心采样到的连通块属于哪些网络"建映射，再看孔的各层标签
    label_nets: dict[tuple[str, int], set[str]] = {}
    for pad in pads.pads:
        if not pad.net or _is_unknown_net(pad.net):
            continue
        for name in _pad_layers(pad, order):
            lbl = _sample_label(rasters[name].labels, tr, pad.x, pad.y, 0.0)
            if lbl > 0:
                label_nets.setdefault((name, lbl), set()).add(pad.net)
    holes_total = 0
    holes_conflict = 0
    for drill in drills:
        for hole in drill.holes:
            if not hole.plated:
                continue
            holes_total += 1
            nets: set[str] = set()
            for name in order:
                lbl = _sample_label(rasters[name].labels, tr, hole.x, hole.y, tr.res)
                if lbl > 0:
                    nets |= label_nets.get((name, lbl), set())
            if len(nets) > 1:
                holes_conflict += 1

    result.stats = {
        "resolution_mm": round(tr.res, 4),
        "coarsened": coarsened,
        "grid": [width, height],
        "layers": {name: rasters[name].region_count for name in order},
        "pads": len(pads.pads),
        "pads_with_copper": len(result.pad_node),
        "nodes": len(result.node_pads),
        "holes": sum(len(d.holes) for d in drills),
        "plated_holes": holes_total,
        "holes_conflict": holes_conflict,
        "regions": region_counts,
        "largest_island_share": largest_share,
    }
    return result


def _pad_layers(pad: Pad, order: list[str]) -> list[str]:
    side = (pad.side or UNKNOWN).lower()
    if side == TOP:
        return [TOP]
    if side == BOTTOM:
        return [BOTTOM]
    if side == THROUGH:
        return order
    # 未知：按焊盘是否金属化判断；SMD 默认顶层
    return order if pad.plated else [TOP]
