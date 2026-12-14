"""炉石对手随从生命值识别引擎。

只依赖 numpy + opencv，不依赖 tesseract，方便 PyInstaller 单文件打包。

识别流程
========
1. 按启用的数字配色（绿 / 白 / 红）各生成一张“同色”掩码，每种颜色独立求连通区，
   血条上的红色箭头因此不会与绿色数字连成一块。
2. 每个槽位动态两遍：宽窗内粗定位数字的垂直范围，收窄到数字高上下各留一点边距作
   窄窗；窄窗内重新求连通区，碰上下边界的高块丢弃（同色干扰），宽度超限的块视为
   粘连丢弃。剩下的连通区各成一块，块数即位数，不需要任何分缝切分。
3. 每个连通区逐像素画到黑底新图，等比归一化后与自学习模板库做相关性打分。
4. 用“合法生命值白名单”（由高度数据表反查得到）做全局约束解码，
   选出总分最高的合法生命值。

模板库可以通过 tools/learn_templates.py 从更多真实截图持续扩充。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

import cv2
import numpy as np

# ---- 槽位几何（基于 1920x1009 实战截图测得的归一化比例） ----
# 对手随从生命值数字"整体中心"在画面中的横向位置
_ANCHOR_X0 = 0.3156
_ANCHOR_DX = 0.06807
# 数字顶部 y、字高
_NUM_Y_TOP = 0.3974
_NUM_HEIGHT = 0.0337
# 单个数字格宽度（相对画面宽度）
_DIGIT_W = 0.0185
_SLOT_COUNT = 7

# ---- 识别区校准（相对画面宽/高的归一化偏移，跨分辨率一致） ----
# 不同机器上炉石画面可能被窗口边框 / UI 缩放带偏数像素，而且每个随从槽位的偏差
# 还各不相同（越靠右往往偏得越多）。因此校准分两层：
#   - 整体偏移 (dx, dy)：7 个槽位一起移动；
#   - 每槽偏移 (slot_dx[s], slot_dy[s]) 与缩放 (slot_scale[s])：单独微调第 s 个槽位。
# 校准模式（F5）下用数字键 + 方向键 / 滚轮写入，切分、识别框、覆盖层共用同一套几何。
_SCALE_MIN = 0.5
_SCALE_MAX = 3.0
_CALIBRATION = {
    "dx": 0.0, "dy": 0.0,
    "slot_dx": [0.0] * _SLOT_COUNT,
    "slot_dy": [0.0] * _SLOT_COUNT,
    "slot_scale": [1.0] * _SLOT_COUNT,
}


def _normalize_slot_list(value, default: float,
                         minimum: float | None = None,
                         maximum: float | None = None) -> list:
    """把传入的「每槽独立值」规整成固定长度 _SLOT_COUNT 的浮点列表。"""
    try:
        seq = list(value)
    except TypeError:
        seq = []
    out = []
    for i in range(_SLOT_COUNT):
        try:
            item = float(seq[i])
        except (IndexError, TypeError, ValueError):
            item = float(default)
        if minimum is not None:
            item = max(minimum, item)
        if maximum is not None:
            item = min(maximum, item)
        out.append(item)
    return out


def set_calibration(dx: float = 0.0, dy: float = 0.0,
                    slot_dx=None, slot_dy=None, slot_scale=None) -> None:
    """设置识别区校准：整体偏移 + 每个随从各自的偏移与缩放。

    slot_* 传 None 表示把该维度重置为出厂值（偏移 0 / 缩放 1.0）。
    """
    _CALIBRATION["dx"] = float(dx)
    _CALIBRATION["dy"] = float(dy)
    _CALIBRATION["slot_dx"] = _normalize_slot_list(slot_dx, 0.0)
    _CALIBRATION["slot_dy"] = _normalize_slot_list(slot_dy, 0.0)
    _CALIBRATION["slot_scale"] = _normalize_slot_list(
        slot_scale, 1.0, _SCALE_MIN, _SCALE_MAX)


def get_calibration() -> dict:
    """当前校准的深拷贝，避免调用方改动内部状态。"""
    return {
        "dx": _CALIBRATION["dx"],
        "dy": _CALIBRATION["dy"],
        "slot_dx": list(_CALIBRATION["slot_dx"]),
        "slot_dy": list(_CALIBRATION["slot_dy"]),
        "slot_scale": list(_CALIBRATION["slot_scale"]),
    }


def slot_params(slot: int) -> tuple:
    """第 slot 个随从识别区的有效参数：整体 + 该槽的偏移，以及缩放倍率。"""
    dx = _CALIBRATION["dx"] + _CALIBRATION["slot_dx"][slot]
    dy = _CALIBRATION["dy"] + _CALIBRATION["slot_dy"][slot]
    return dx, dy, _CALIBRATION["slot_scale"][slot]


def slot_center(slot: int, w: int, h: int) -> tuple:
    """某个对手随从血量数字中心的像素坐标（含整体 + 该槽的校准偏移）。

    识别切分与覆盖层标注都从这里取坐标，保证“看到的识别框”和“实际切分位置”
    永远是同一个地方。
    """
    dx, dy, _ = slot_params(slot)
    x = (_ANCHOR_X0 + slot * _ANCHOR_DX + dx) * w
    y = (_NUM_Y_TOP + _NUM_HEIGHT / 2.0 + dy) * h
    return x, y


def slot_digit_band(w: int, h: int, slot: int = 0) -> tuple:
    """血量数字带的像素范围 (y0, y1)（含整体 + 该槽的纵向偏移与缩放）。"""
    _, dy, scale = slot_params(slot)
    cy = _NUM_Y_TOP + _NUM_HEIGHT / 2.0 + dy
    if abs(scale - 1.0) < 1e-9:
        # 出厂大小：保留历史算式，避免浮点取舍差异影响既有回归
        y0 = int((_NUM_Y_TOP - 0.003 + dy) * h)
        y1 = int((_NUM_Y_TOP + _NUM_HEIGHT + 0.005 + dy) * h)
    else:
        y0 = int((cy - (_NUM_HEIGHT / 2.0 + 0.003) * scale) * h)
        y1 = int((cy + (_NUM_HEIGHT / 2.0 + 0.005) * scale) * h)
    return max(0, y0), min(h, y1)


def slot_digit_width(slot: int, w: int) -> float:
    """第 slot 个随从单个数字格的像素宽度（含该槽的缩放倍率）。

    缩放以槽位中心（= 两位数之间的分缝）为基准，所以放大 / 缩小时分缝不动，
    只是每个数字格变宽，用于把血量数字完整套住。
    """
    return _DIGIT_W * w * _CALIBRATION["slot_scale"][slot]


def slot_roi_rects(w: int, h: int, slot: int | None = None) -> dict:
    """返回识别框的屏幕像素坐标，供覆盖层/预览画出“识别区域”。

    每槽给出：
      - ``window``：找墨迹、粗定位数字带的检测窗（黄框，真正读取像素的范围）；
      - ``center``：该槽数字带的中心（画十字用）。
    新流程不再按固定物理格切分两位数字，所以这里不再给出“十位/个位”双格；
    数字在窄窗内由连通区自行分出，块数即位数。
    这与 extract_slot_glyphs 的实际定位共用同一套常量与校准偏移，
    画出的框就是程序真正读取的像素区域。
    """
    out = {}
    slots = range(_SLOT_COUNT) if slot is None else (slot,)
    for s in slots:
        # 每槽各自的大小与纵向位置：识别框与实际定位始终共用这一份几何
        digit_w = slot_digit_width(s, w)
        y0, y1 = slot_digit_band(w, h, s)
        cx, _ = slot_center(s, w, h)
        win = (int(cx - digit_w * 1.25), y0, int(cx + digit_w * 1.25), y1)
        out[s] = {"window": win, "center": (int(cx), int((y0 + y1) / 2))}
    return out

# HSV 颜色阈值
# 绿色：满血 / 被增益的生命值数字；红色：受伤的生命值数字（谜题模式可关）；
# 白色：谜题里另一种常见的数字配色（低饱和 + 高亮度）。
_GREEN_LOW, _GREEN_HIGH = (40, 120, 90), (85, 255, 255)
_RED1_LOW, _RED1_HIGH = (0, 120, 90), (10, 255, 255)
_RED2_LOW, _RED2_HIGH = (165, 120, 90), (180, 255, 255)
_WHITE_LOW, _WHITE_HIGH = (0, 0, 200), (180, 60, 255)

# 同色连通区筛选参数
# 面积下限：数字块实测 139~259 像素，抓屏噪点 <= 20 像素，取 60 可安全分开。
_COMPONENT_MIN_AREA = 60
# 单块宽度上限：超过 digit_w 的这个比例，视为两字粘连或混入多余墨迹。
_GLYPH_WIDE_RATIO = 0.95
# 窄窗上下边距（相对画面高；1080p 约 1 像素）
_BAND_MARGIN_RATIO = 0.001

GLYPH_SIZE = 32


def build_color_masks(bgr: np.ndarray, use_green: bool = True,
                      use_white: bool = True,
                      use_red: bool = False) -> List[np.ndarray]:
    """按启用的数字配色，各生成一张“同色”前景掩码。

    关键：每种颜色各成一张掩码、各自求连通区。血条上的红色标记与绿色数字
    在画面上像素紧邻，若合成一张掩码就会被算成同一个连通区，把十位与个位
    焊在一起——这正是两位数个位 1↔7、5↔3、0↔6 抖动的根源。分开后红块只
    落在红色掩码里，绿色数字各自成块。

    三种配色都没开时回退到绿色，避免返回空列表导致整屏读不出。
    """
    if not (use_green or use_white or use_red):
        use_green = True
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    masks: List[np.ndarray] = []
    if use_green:
        masks.append(cv2.inRange(hsv, np.array(_GREEN_LOW, np.uint8),
                                 np.array(_GREEN_HIGH, np.uint8)))
    if use_white:
        masks.append(cv2.inRange(hsv, np.array(_WHITE_LOW, np.uint8),
                                 np.array(_WHITE_HIGH, np.uint8)))
    if use_red:
        masks.append(cv2.inRange(hsv, np.array(_RED1_LOW, np.uint8),
                                 np.array(_RED1_HIGH, np.uint8))
                     | cv2.inRange(hsv, np.array(_RED2_LOW, np.uint8),
                                   np.array(_RED2_HIGH, np.uint8)))
    return masks


def build_color_mask(bgr: np.ndarray) -> np.ndarray:
    """兼容旧接口：绿色 + 红色合并掩码（新流程请用 build_color_masks）。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    green = cv2.inRange(hsv, _GREEN_LOW, _GREEN_HIGH)
    red1 = cv2.inRange(hsv, _RED1_LOW, _RED1_HIGH)
    red2 = cv2.inRange(hsv, _RED2_LOW, _RED2_HIGH)
    return green | red1 | red2


def _trim(glyph: np.ndarray) -> Optional[np.ndarray]:
    ys, xs = np.where(glyph > 0)
    if len(xs) == 0:
        return None
    return glyph[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def normalize_glyph(glyph: np.ndarray, size: int = GLYPH_SIZE) -> np.ndarray:
    """等比缩放并居中到 size x size，保持字形比例。"""
    h, w = glyph.shape
    scale = (size - 2) / max(h, w)
    nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
    resized = cv2.resize(glyph.astype(np.uint8), (nw, nh), interpolation=cv2.INTER_NEAREST)
    canvas = np.zeros((size, size), np.uint8)
    y0 = (size - nh) // 2
    x0 = (size - nw) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = resized
    return canvas


@dataclass
class SlotReading:
    """单个槽位的识别结果。"""
    slot: int
    hp: Optional[int]                 # 识别出的生命值，空槽为 None
    confidence: float                 # 0~1
    digits: int                       # 数字位数（0 表示空槽）


class DigitRecognizer:
    """自学习数字模板识别器。

    模板库结构：{数字字符: [二值字形, ...]}，字形为归一化后的 0/1 矩阵。
    出厂时从 assets/builtin_templates.npz 载入，运行时可叠加用户自学习模板。
    """

    def __init__(self, templates: Optional[Dict[str, List[np.ndarray]]] = None):
        self.templates: Dict[str, List[np.ndarray]] = templates or {}
        # 预计算的标准化位移库：{数字: (K, N*N) 浮点矩阵}，K=模板数×位移数。
        # 匹配时只需一次矩阵乘，避免“模板×位移”的多层 Python 循环，
        # 模板增多后仍保持毫秒级识别（详见 tests/test_recognition.py 性能断言）。
        self._bank: Dict[str, np.ndarray] = {}
        self._build_bank()

    # ---- 向量化匹配 ----
    # 字形平移对齐的搜索半径（像素），与历史实现保持一致
    MATCH_SHIFT = 2

    @staticmethod
    def _zscore_flat(glyph: np.ndarray) -> np.ndarray:
        gf = glyph.astype(np.float32)
        return ((gf - gf.mean()) / (gf.std() + 1e-6)).reshape(-1)

    def _build_bank(self) -> None:
        """为每个数字构建“全部模板 × 全部允许位移”的标准化展平矩阵。"""
        shifts = [(dy, dx)
                  for dy in range(-self.MATCH_SHIFT, self.MATCH_SHIFT + 1)
                  for dx in range(-self.MATCH_SHIFT, self.MATCH_SHIFT + 1)]
        self._bank = {}
        for digit, glyphs in self.templates.items():
            rows = []
            for tpl in glyphs:
                base = self._zscore_flat(tpl).reshape(GLYPH_SIZE, GLYPH_SIZE)
                for dy, dx in shifts:
                    rows.append(np.roll(np.roll(base, dy, 0), dx, 1).reshape(-1))
            if rows:
                self._bank[digit] = np.stack(rows, axis=0)

    # ---- 持久化 ----
    @classmethod
    def load(cls, path: str) -> "DigitRecognizer":
        data = np.load(path, allow_pickle=False)
        templates: Dict[str, List[np.ndarray]] = {}
        prefix = "t_"
        for key in data.files:
            if not key.startswith(prefix):
                continue
            digit = key[len(prefix):]
            arr = data[key]
            if arr.ndim == 2:
                arr = arr[None, ...]
            templates[digit] = [g.astype(np.uint8) for g in arr]
        return cls(templates)

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        blob = {}
        for digit, glyphs in self.templates.items():
            if not glyphs:
                continue
            blob[f"t_{digit}"] = np.stack(glyphs, axis=0).astype(np.uint8)
        np.savez_compressed(path, **blob)

    def add_glyphs(self, glyphs_by_digit: Dict[str, Sequence[np.ndarray]]) -> None:
        """新增字形模板。

        传入的既可以是原始墨迹字形（任意尺寸），也可以是已经归一化的
        GLYPH_SIZE×GLYPH_SIZE 字形；后者不再做二次归一化，避免把已居中、
        已等比缩放的模板再次缩放而破坏形状（历史缺陷：合并模板库时旧模板
        被二次归一化，导致识别率下降）。
        """
        for digit, glyphs in glyphs_by_digit.items():
            bucket = self.templates.setdefault(str(digit), [])
            for g in glyphs:
                arr = (g > 0).astype(np.uint8)
                if arr.shape != (GLYPH_SIZE, GLYPH_SIZE):
                    arr = normalize_glyph(arr)
                bucket.append(arr)
        self._build_bank()

    def digit_count(self) -> int:
        return len(self.templates)

    # ---- 匹配 ----
    def score_digits(self, glyph: np.ndarray) -> Dict[str, float]:
        """字形对 0-9 各数字的最佳相关分（向量化；含小位移对齐）。"""
        gz = self._zscore_flat(glyph)
        denom = float(GLYPH_SIZE * GLYPH_SIZE)
        return {digit: float((matrix @ gz).max() / denom)
                for digit, matrix in self._bank.items()}

    def _best_score(self, glyph: np.ndarray, digit: str, shift: int = 2) -> float:
        """保留兼容接口：字形与某个数字的最佳相关分。

        shift 参数仅用于兼容旧调用，实际位移在加载模板时已按 MATCH_SHIFT 预计算。
        """
        matrix = self._bank.get(digit)
        if matrix is None:
            return -1.0
        gz = self._zscore_flat(glyph)
        return float((matrix @ gz).max() / (GLYPH_SIZE * GLYPH_SIZE))


def _isolate_main_component(cell: np.ndarray,
                            min_ratio: float = 0.25,
                            min_area: int = 20) -> np.ndarray:
    """只保留格子内面积足够大的主连通域，去掉贴边的细长杂墨。

    两位数字的物理格子边界难免会切到相邻数字的一两条边缘像素，或切进随从
    卡片的绿色边框；这些杂墨与数字主体不是同一连通域，却会把包围盒从 24px
    撑到 32px，归一化后形状失真（历史上 50→52、59→50 就是这么来的）。
    这里丢弃明显小于主体的碎块，只留下数字本身。
    """
    n, labels, stats, _ = cv2.connectedComponentsWithStats(cell, 8)
    if n <= 1:
        return cell
    areas = [(int(stats[k][4]), k) for k in range(1, n)]
    if not areas:
        return cell
    biggest = max(a for a, _ in areas)
    keep = np.zeros_like(cell)
    for a, k in areas:
        if a >= max(min_area, min_ratio * biggest):
            keep[labels == k] = 1
    return keep


def _safe_sub(band: np.ndarray, y0: int, y1: int, x0: int, x1: int):
    """边界裁剪后的安全切片；宽或高为 0 时返回 None。

    自适应分缝在墨迹紧贴格子边缘时可能切出宽 0 的子图，直接传给
    cv2.connectedComponentsWithStats 会触发
    ``(-215:Assertion failed) !img.empty()`` 让 learn 脚本整批中断。
    """
    hh, ww = band.shape[:2]
    y0, y1 = max(0, y0), min(hh, y1)
    x0, x1 = max(0, x0), min(ww, x1)
    if x1 <= x0 or y1 <= y0:
        return None
    return band[y0:y1, x0:x1]


# 自适应分缝参数（仅在固定物理格切歪时回退使用）
# 用数字最顶部这一比例的行投影定位两字间隙——最顶部只有数字本身，
# 不会被数字下方的随从装饰横条干扰。
_SPLIT_TOP_RATIO = 0.40
# 在理论两字中界左右多宽的范围内搜索分缝（相对单字宽）
_SPLIT_SEARCH_RATIO = 0.30
# 触发自适应分缝的固定格切分异常判据：
# 十位格墨迹宽于此（一个格子塞进两个字的笔画）且个位格窄于此（几乎切空）。
_SPLIT_TENS_WIDE = 0.57
_SPLIT_ONES_NARROW = 0.36


def _split_two_digits_adaptive(band: np.ndarray,
                               win_x0: int,
                               cx: float,
                               digit_w: float) -> List[np.ndarray]:
    """固定物理格切歪时的兜底切分：按墨迹自适应找两字间隙再切开。

    成因：不同分辨率 / 抓屏链路下，随从槽位相对标定几何可能整体偏移数像素；
    若数字下方还有同色的随从装饰横条把两个数字焊成一个连通体，固定物理格会把
    个位数字的左半劈进十位格（实测 14 被切成两个"1"）。

    做法：
    1. 只看数字最顶部 ``_SPLIT_TOP_RATIO`` 行的列投影（此处无装饰横条），
       在理论中界附近找墨量低谷作为两字真间隙；
    2. 在该间隙、数字底线以下清掉 1-3 列，断开连接两个数字的装饰横桥；
    3. 左右各保留"顶部伸入数字行段"的主连通域，丢弃纯底部装饰块后裁剪。
    """
    hh, ww = band.shape[:2]
    rows = np.where(band.sum(axis=1) > 0)[0]
    cols = np.where(band.sum(axis=0) > 0)[0]
    if len(rows) == 0 or len(cols) == 0:
        return []
    by0, by1 = int(rows.min()), int(rows.max())
    bx0, bx1 = int(cols.min()), int(cols.max())

    top_n = max(3, int((by1 - by0 + 1) * _SPLIT_TOP_RATIO))
    col_profile = band[by0:by0 + top_n, bx0:bx1 + 1].sum(axis=0)
    center_rel = int(cx - win_x0) - bx0
    search = max(2, int(digit_w * _SPLIT_SEARCH_RATIO))
    lo = max(0, center_rel - search)
    hi = min(len(col_profile), center_rel + search + 1)
    seam = bx0 + lo + int(np.argmin(col_profile[lo:hi]))

    # 数字底线以下、分缝两侧各 1 列清墨，只断装饰横桥，不碰数字自身笔画
    cleaned = band.copy()
    cut_x0 = max(bx0, seam - 1)
    cut_x1 = min(ww, seam + 2)
    cleaned[by0 + top_n:by1 + 1, cut_x0:cut_x1] = 0

    glyphs: List[np.ndarray] = []
    for x0c, x1c in ((bx0, seam), (seam + 1, bx1 + 1)):
        sub_raw = _safe_sub(cleaned, by0, by1 + 1, x0c, x1c)
        if sub_raw is None or sub_raw.size == 0:
            continue
        sub = _isolate_main_component(sub_raw, min_ratio=0.30)
        # 只保留顶部伸入数字行段的连通域（数字本体），剔除纯底部装饰块
        n2, labels, stats2, _ = cv2.connectedComponentsWithStats(sub, 8)
        keep = np.zeros_like(sub)
        for k in range(1, n2):
            if int(stats2[k][1]) < top_n:
                keep[labels == k] = 1
        ys, xs = np.where(keep > 0)
        if len(xs) < 15:
            continue
        glyphs.append(keep[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    return glyphs


def _mask_components(mask: np.ndarray, x0: int, y0: int, x1: int, y1: int,
                     min_area: int) -> List[dict]:
    """在窗口内取 8 邻域连通区。

    返回每块的像素几何与两个判定标志：
      - ``sub``：按块裁出的布尔掩码（用于"逐像素画到黑底新图"）；
      - ``touch_top`` / ``touch_bot``：是否贴住窗口上下边界。
    """
    sub = (mask[y0:y1, x0:x1] > 0).astype(np.uint8)
    out: List[dict] = []
    if sub.size == 0:
        return out
    hh, ww = sub.shape[:2]
    n, labels, stats, _ = cv2.connectedComponentsWithStats(sub, 8)
    for k in range(1, n):
        bx, by, bw, bh, area = (int(v) for v in stats[k])
        if area < min_area or bw < 3:
            continue
        out.append({
            "x": bx + x0, "y": by + y0, "w": bw, "h": bh, "area": area,
            "touch_top": by == 0, "touch_bot": by + bh == hh,
            "sub": labels[by:by + bh, bx:bx + bw] == k,
        })
    return out


def extract_slot_glyphs(masks, slot: int,
                        min_area: int = _COMPONENT_MIN_AREA,
                        wide_ratio: float = _GLYPH_WIDE_RATIO) -> List[np.ndarray]:
    """按“同色连通区”提取某个槽位的生命值单数字字形（已裁剪、未归一化）。

    ``masks`` 可以是单张掩码，也可以是 :func:`build_color_masks` 返回的列表；
    不同颜色的连通区**分开求**，互不相连，所以血条的红色箭头不会和绿色数字
    连成一块。

    流程（动态两遍）：
    1. 宽窗内对每张掩码求连通区（面积 >= ``min_area``），用合格块聚出数字带；
       两个数字的垂直起点常差 1 像素，取中位会把其中一个判成碰边，故起点取
       **下中位**、终点取**上中位**（外扩中位区间）；
    2. 数字带上下各留一点边距作窄窗，重新求连通区；
    3. 上下**碰窄窗边界**的块丢弃——比数字高的同色干扰（如红箭头高 32px）在
       窄窗（约数字高 +2px）里必然顶到边界；较数字矮的按面积下限丢弃；
    4. 宽度超过 ``digit_w * wide_ratio`` 的块视为粘连，丢弃；
    5. 剩下的按 x 排序，块数就是位数（1 位 / 2 位），不需要任何分缝。
    """
    if isinstance(masks, np.ndarray):
        masks = [masks]
    if not masks:
        return []
    h, w = masks[0].shape[:2]
    cx, _ = slot_center(slot, w, h)
    digit_w = slot_digit_width(slot, w)
    y0, y1 = slot_digit_band(w, h, slot)
    wx0 = max(0, int(cx - digit_w * 1.25))
    wx1 = min(w, int(cx + digit_w * 1.25))
    if wx1 <= wx0 or y1 <= y0:
        return []

    # 第一遍：宽窗内粗定位数字的垂直范围
    coarse: List[dict] = []
    for m in masks:
        coarse += _mask_components(m, wx0, y0, wx1, y1, min_area)
    if not coarse:
        return []
    lo = sorted(c["y"] for c in coarse)
    hi = sorted(c["y"] + c["h"] for c in coarse)
    dy0 = lo[(len(lo) - 1) // 2]
    dy1 = hi[len(hi) // 2]
    margin = max(1, int(round(h * _BAND_MARGIN_RATIO)))
    ny0 = max(0, dy0 - margin)
    ny1 = min(h, dy1 + margin)

    # 第二遍：窄窗内取连通区，碰上下边界的高块丢弃
    max_w = digit_w * wide_ratio
    fine: List[dict] = []
    for m in masks:
        for c in _mask_components(m, wx0, ny0, wx1, ny1, min_area):
            if c["touch_top"] or c["touch_bot"]:
                continue
            if c["w"] > max_w:
                continue
            fine.append(c)
    fine.sort(key=lambda c: c["x"])

    glyphs: List[np.ndarray] = []
    for c in fine:
        g = c["sub"].astype(np.uint8)
        ys, xs = np.where(g > 0)
        if len(xs) == 0:
            continue
        glyphs.append(g[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    return glyphs


class HpRecognizer:
    """组合"数字识别器 + 合法生命值白名单"做整屏识别。"""

    def __init__(self, digit_recognizer: DigitRecognizer, valid_hp: Optional[set] = None,
                 use_green: bool = True, use_white: bool = True, use_red: bool = False,
                 min_area: int = _COMPONENT_MIN_AREA,
                 wide_ratio: float = _GLYPH_WIDE_RATIO):
        self.dr = digit_recognizer
        # 不提供白名单时退化为 0-99
        self.valid_hp = valid_hp if valid_hp is not None else set(range(100))
        # 数字配色开关：谜题通常只有绿色 / 白色数字；普通对局里受伤随从变红再开红色
        self.use_green = bool(use_green)
        self.use_white = bool(use_white)
        self.use_red = bool(use_red)
        self.min_area = int(min_area)
        self.wide_ratio = float(wide_ratio)

    def read_screen(self, bgr: np.ndarray) -> List[SlotReading]:
        masks = build_color_masks(bgr, self.use_green, self.use_white, self.use_red)
        results: List[SlotReading] = []
        for slot in range(_SLOT_COUNT):
            raw_glyphs = extract_slot_glyphs(masks, slot, self.min_area, self.wide_ratio)
            if not raw_glyphs:
                results.append(SlotReading(slot=slot, hp=None, confidence=0.0, digits=0))
                continue
            glyphs = [normalize_glyph((g > 0).astype(np.uint8)) for g in raw_glyphs]
            hp, conf = self._decode(glyphs)
            results.append(SlotReading(slot=slot, hp=hp, confidence=conf, digits=len(glyphs)))
        return results

    def _decode(self, glyphs: List[np.ndarray]):
        """位数由几何切分严格决定；在该位数的合法生命值白名单里选总分最高者。"""
        per_pos = [self.dr.score_digits(g) for g in glyphs]

        def pos_score(position: int, digit: int) -> float:
            return per_pos[position].get(str(digit), -1.0)

        lo, hi = (0, 9) if len(glyphs) == 1 else (10, 99)
        best_hp, best_score = None, -1e9
        for hp in self.valid_hp:
            if lo <= hp <= hi:
                digits = [hp] if len(glyphs) == 1 else (hp // 10, hp % 10)
                s = sum(pos_score(i, d) for i, d in enumerate(digits))
                if s > best_score:
                    best_score, best_hp = s, hp

        if best_hp is None:
            # 该位数在白名单中没有候选（极端情况）：直接逐位取最大
            best_hp = int("".join(max(p, key=p.get) for p in per_pos))
        confidence = float(np.clip((best_score / len(glyphs) + 1) / 2, 0, 1))
        return best_hp, confidence
