"""覆盖层标注的几何与内容计算（与界面库无关，便于测试与复用）。

每个对手随从显示两行字：
    第一行：当前高度（低于警戒红色，否则蓝色）
    第二行：高度变化提示（下降 ↓N 黄色、上升 ↑N 绿色、不变 ~~ 浅灰白；
            首次识别该随从时不显示第二行）

两行字位于随从血量数字的 left / right 一侧，并与血量数字保持同一高度。
坐标统一以 1920x1080 为设计基准，再按实际分辨率等比缩放。
"""
from __future__ import annotations

from typing import List, Tuple

from .calibration import slot_summary
from .recognizer import slot_center
from .state import SlotState, delta_indicator

# 覆盖层几何设计基准（坐标以 1920x1080 为基准，再按实际分辨率等比缩放）
_REF_H = 1080.0
_REF_W = 1920.0

_DELTA_COLOR_ATTR = {
    "drop": "color_drop",
    "rise": "color_rise",
    "flat": "color_flat",
}


def slot_anchor(slot: int, screen_w: int, screen_h: int) -> Tuple[float, float]:
    """随从血量数字的中心坐标（像素，含校准偏移）。"""
    return slot_center(slot, screen_w, screen_h)


def label_lines(state: SlotState, cfg) -> List[Tuple[str, str]]:
    """返回标注的每一行 [(文本, 颜色)]，第一行高度、第二行变化提示。

    两种特殊状态（都只在校准模式下出现）：
    - ``state.stale``：本轮没识别到该随从，沿用上一次结果。两行统一用灰色
      （``color_stale``），第二行写"未识别"，避免把缓存下来的旧读数误当成本轮读数；
    - ``state.basis``：刚按校准热键进来时回退出来的上一轮结果，也就是本次校准的
      对比基准。第一行仍按警戒高度上红 / 蓝（它是个真实高度），第二行用
      ``color_basis`` 写"基准"，提示新的识别结果将与它比较。
    """
    if getattr(state, "stale", False) and state.height is not None:
        stale_color = getattr(cfg, "color_stale", "#9CA3AF")
        return [(str(state.height), stale_color), ("未识别", stale_color)]

    height_color = cfg.color_warn if state.height < cfg.warn_height else cfg.color_safe

    if getattr(state, "basis", False) and state.height is not None:
        basis_color = getattr(cfg, "color_basis", "#A78BFA")
        return [(str(state.height), height_color), ("基准", basis_color)]

    lines: List[Tuple[str, str]] = [(str(state.height), height_color)]

    indicator = delta_indicator(state.delta, cfg.flat_symbol)
    if indicator is not None:
        kind, text = indicator
        lines.append((text, getattr(cfg, _DELTA_COLOR_ATTR[kind])))
    return lines


def hp_anchor(slot: int, screen_w: int, screen_h: int, cfg):
    """返回识别生命值（显示在血量数字正上方）的锚点 (x, y, anchor)。

    以随从血量数字中心为基准，水平居中（anchor='center'），纵向由
    config 的 hp_overlay_offset_y 控制（默认在血量上方）。
    """
    x, y = slot_anchor(slot, screen_w, screen_h)
    sy = screen_h / _REF_H
    y += getattr(cfg, "hp_overlay_offset_y", -46) * sy
    return x, y, "center"


def label_anchor(slot: int, screen_w: int, screen_h: int, cfg):
    """返回标注块的锚点 (x, y, anchor)。

    anchor 为 tkinter 文本锚点：'e' 表示右对齐（文字在锚点左侧），
    'w' 表示左对齐。两行字整体在垂直方向以 y 为中心。
    """
    x, y = slot_anchor(slot, screen_w, screen_h)
    sx = screen_w / _REF_W
    sy = screen_h / _REF_H
    # 额外偏移：横向按屏幕宽度缩放、纵向按屏幕高度缩放；取负值时向左 / 向上微调
    x += getattr(cfg, "overlay_offset_x", 0) * sx
    y += getattr(cfg, "overlay_offset_y", 0) * sy
    gap = cfg.label_gap * sy
    if cfg.label_side == "right":
        return x + gap, y, "w"
    return x - gap, y, "e"


# ---------------- HUD（屏幕角落的常驻状态条） ----------------

_BUTTON_CN = {"right": "右键", "left": "左键", "middle": "中键"}
_HUD_CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def button_label(trigger_button: str) -> str:
    """把配置里的鼠标键名转成中文（right -> 右键）。"""
    return _BUTTON_CN.get(trigger_button, trigger_button)


def hud_lines(status, cfg):
    """把运行状态快照转成 HUD 的若干行 [(文本, 颜色)]。

    第一行是监听/识别状态，第二行是最近一次识别结果，
    诊断模式下追加一行最近鼠标事件，用于确认全局钩子是否真的收到输入。
    """
    button = button_label(cfg.trigger_button)
    lines = []

    listener_ok = status.get("listener_ok")
    if listener_ok is False:
        err = status.get("listener_error") or "未知原因"
        lines.append((f"× 鼠标监听不可用：{err}", cfg.color_warn))
    elif status.get("scanning"):
        lines.append(("● 正在识别…", cfg.color_drop))
    elif listener_ok is None:
        lines.append(("… 正在启动全局鼠标监听", cfg.color_flat))
    else:
        lines.append((
            f"▶ 监听中 · 鼠标{button} · 已触发 {status.get('trigger_count', 0)} 次",
            cfg.color_safe,
        ))

    last_error = status.get("last_error")
    if last_error:
        lines.append((f"× 识别失败：{last_error}", cfg.color_warn))
    elif status.get("last_time"):
        found = int(status.get("last_slots") or 0)
        what = f"识别 {found} 个随从" if found > 0 else "未识别到对手随从"
        lines.append((
            f"{status['last_time']} · {what} · {int(status.get('last_elapsed_ms') or 0)} ms",
            cfg.color_flat,
        ))
    else:
        lines.append((f"就绪：按下鼠标{button}识别对手随从高度", cfg.color_flat))

    if status.get("diagnose"):
        lines.append((
            f"[诊断] 最近鼠标事件：{status.get('last_mouse') or '（尚未收到）'}",
            cfg.color_flat,
        ))
    return lines


def hud_anchor(screen_w: int, screen_h: int, cfg):
    """返回 HUD 块的锚点 (x, y, anchor, downward)。

    anchor 为 tkinter 文本锚点（'nw'/'ne'/'sw'/'se'）；downward 表示行依次向下排列
    （顶部角落为 True，底部角落为 False，行从下往上排）。
    """
    sy = screen_h / _REF_H
    margin = cfg.hud_margin * sy
    corner = cfg.hud_corner if cfg.hud_corner in _HUD_CORNERS else "top-left"
    if corner == "top-right":
        return screen_w - margin, margin, "ne", True
    if corner == "bottom-left":
        return margin, screen_h - margin, "sw", False
    if corner == "bottom-right":
        return screen_w - margin, screen_h - margin, "se", False
    return margin, margin, "nw", True


def roi_hint_lines(cfg, slot: int, screen_w: int, screen_h: int) -> List[str]:
    """校准模式顶部提示条的文字（实机覆盖层与离线示意图共用同一份文案）。

    第一行：操作方式（数字键选随从 / 方向键微调 / 滚轮缩放，含步长）；
    第二行：当前选中的随从，以及它的位置偏移（屏幕像素）与大小倍率；
    第三行：进来时已把基准回退到上一轮结果（第二行显示紫色"基准"）；
    第四行：本次没识别到的随从沿用上一次结果（灰色）。
    """
    hotkey = getattr(cfg, "calibrate_hotkey", "<f5>")
    step = int(getattr(cfg, "roi_step_px", 1))
    step_fast = int(getattr(cfg, "roi_step_fast_px", 5))
    info = slot_summary(cfg, slot, screen_w, screen_h)
    target = ("全部 7 个随从" if info["slot"] < 0
              else "随从 %d（共 7 个）" % (info["slot"] + 1))
    return [
        "校准模式 · 数字键 1-7 选随从（0=全部） · 方向键微调 %dpx"
        "（按住 Shift %dpx） · 滚轮缩放大小" % (step, step_fast),
        "当前：%s   位置偏移 %+d, %+d px   大小 %.2f 倍   再按 %s 退出并保存"
        % (target, info["dx_px"], info["dy_px"], info["scale"], hotkey),
        "已回退到上一轮结果作基准（第二行紫色「基准」），新的识别结果与它比较升降",
        "本次未识别到的随从沿用上一次结果（灰色），便于反复右键识别对比升降变化",
    ]
