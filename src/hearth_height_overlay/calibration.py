"""识别区校准的纯逻辑（可在无界面环境下单测）。

校准模式（默认 F5）下的三种操作：
    数字键 1-7   选中某个随从的识别区（0 = 全部 7 个一起）
    方向键      把选中的识别区平移若干屏幕像素
    滚轮        把选中的识别区放大 / 缩小

本模块只负责"改 config 里的哪几个数字"，不接触界面：改完之后由 main
统一同步给 recognizer（切分几何）与 Overlay（画出来的框），两者共用同一份几何。

单位（重要）
------------
config 里存的是**相对画面宽 / 高的比例**（跨分辨率等比生效），
而用户操作时想的是**屏幕像素**，两者按屏幕尺寸换算：

    比例 = 像素 / 画面宽（横向）、像素 / 画面高（纵向）

为什么需要"每个随从单独校准"
----------------------------
随从槽位与画面边框的偏差在不同机器、不同窗口形态下不一样，且越靠右偏得越多；
只调整体偏移会出现"第 1 个对准了、第 7 个还差两三像素"。识别框只差 1 个像素压在
数字笔画边缘时，同一个数字就会在 1/7、5/3、0/6 之间反复横跳——这正是逐个随从
逐像素微调要解决的问题。
"""
from __future__ import annotations

SLOT_COUNT = 7
# 识别区缩放的可调范围（滚轮放大 / 缩小都不会超出这个区间）
SCALE_MIN = 0.5
SCALE_MAX = 3.0


def _list_attr(cfg, name: str, default: float) -> list:
    """读取 config 里的"每槽独立值"，补齐 / 裁剪成长度固定的浮点列表。

    config 加载时已经规整过一次，这里再兜一层，避免用户手改坏了配置后越界。
    """
    try:
        seq = list(getattr(cfg, name, None) or [])
    except TypeError:
        seq = []
    out = []
    for i in range(SLOT_COUNT):
        try:
            out.append(float(seq[i]))
        except (IndexError, TypeError, ValueError):
            out.append(float(default))
    return out


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def nudge_slot(cfg, slot: int, dpx: int, dpy: int,
               screen_w: int, screen_h: int) -> None:
    """把识别区平移 (dpx, dpy) 个屏幕像素；slot < 0 表示 7 个一起平移。

    slot < 0 时改的是整体偏移（roi_offset_x / roi_offset_y），
    否则只改该槽的独立偏移，互不影响。
    """
    if screen_w <= 0 or screen_h <= 0:
        return
    if slot < 0:
        cfg.roi_offset_x = float(getattr(cfg, "roi_offset_x", 0.0) or 0.0) + dpx / float(screen_w)
        cfg.roi_offset_y = float(getattr(cfg, "roi_offset_y", 0.0) or 0.0) + dpy / float(screen_h)
        return
    if not 0 <= slot < SLOT_COUNT:
        return
    xs = _list_attr(cfg, "roi_slot_offset_x", 0.0)
    ys = _list_attr(cfg, "roi_slot_offset_y", 0.0)
    xs[slot] += dpx / float(screen_w)
    ys[slot] += dpy / float(screen_h)
    cfg.roi_slot_offset_x = xs
    cfg.roi_slot_offset_y = ys


def scale_slot(cfg, slot: int, delta: float,
               minimum: float = SCALE_MIN, maximum: float = SCALE_MAX) -> None:
    """把识别区放大 / 缩小 delta 倍；slot < 0 表示 7 个一起（各自增量相同）。"""
    scales = _list_attr(cfg, "roi_slot_scale", 1.0)
    if slot < 0:
        for i in range(SLOT_COUNT):
            scales[i] = _clamp(scales[i] + delta, minimum, maximum)
    elif 0 <= slot < SLOT_COUNT:
        scales[slot] = _clamp(scales[slot] + delta, minimum, maximum)
    else:
        return
    cfg.roi_slot_scale = scales


def slot_summary(cfg, slot: int, screen_w: int, screen_h: int) -> dict:
    """选中槽位当前的"位置偏移（屏幕像素）+ 大小倍率"，供界面提示条显示。

    slot < 0（全部）时，位置取整体偏移，大小取 7 个槽位的平均值。
    """
    scales = _list_attr(cfg, "roi_slot_scale", 1.0)
    if slot < 0:
        dx = float(getattr(cfg, "roi_offset_x", 0.0) or 0.0)
        dy = float(getattr(cfg, "roi_offset_y", 0.0) or 0.0)
        scale = sum(scales) / float(SLOT_COUNT)
    else:
        offs_x = _list_attr(cfg, "roi_slot_offset_x", 0.0)
        offs_y = _list_attr(cfg, "roi_slot_offset_y", 0.0)
        dx = offs_x[slot] if 0 <= slot < SLOT_COUNT else 0.0
        dy = offs_y[slot] if 0 <= slot < SLOT_COUNT else 0.0
        scale = scales[slot] if 0 <= slot < SLOT_COUNT else 1.0
    return {
        "slot": slot,
        "dx_px": int(round(dx * screen_w)),
        "dy_px": int(round(dy * screen_h)),
        "scale": scale,
    }
