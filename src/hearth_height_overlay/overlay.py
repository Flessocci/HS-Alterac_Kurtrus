"""透明、置顶、点击穿透的覆盖层（Windows）。

使用 tkinter：
- 全屏无边框、透明色穿透（-transparentcolor），并设置 WS_EX_TRANSPARENT 让鼠标点击穿透；
- 在每个对手随从的血量数字一侧，与血量同一高度绘制两行文字：
    第一行：当前高度（低于警戒为红色，安全为蓝色）
    第二行：相比上一次的变化提示（下降 ↓N 黄色、上升 ↑N 绿色、不变 ~~ 浅灰白；
            首次识别不显示第二行）
- 在屏幕角落绘制常驻状态条（HUD）：监听状态、触发次数、最近识别结果与耗时，
  见 ``render_hud``。标注与 HUD 分属不同图层（tag），互不覆盖。

标注与 HUD 的坐标、内容计算集中在 layout.py，预览脚本与本模块共用同一套逻辑。

注意：独占全屏（Exclusive Fullscreen）下覆盖层无法显示，请在炉石设置里把
画面模式改为"窗口化"或"全屏（无边框窗口）"。
"""
from __future__ import annotations

import logging
import sys
import tkinter as tk
from typing import Dict, List, Tuple

try:
    from .layout import hp_anchor, hud_anchor, label_anchor, label_lines, roi_hint_lines
    from .recognizer import slot_roi_rects
    from .state import SlotState
except ImportError:  # 直接运行本文件（无包上下文）时的兜底
    from layout import (  # type: ignore
        hp_anchor,
        hud_anchor,
        label_anchor,
        label_lines,
        roi_hint_lines,
    )
    from recognizer import slot_roi_rects  # type: ignore
    from state import SlotState  # type: ignore

_log = logging.getLogger("hearth_height_overlay")

# 覆盖层几何以 1920x1080 设计基准，再按实际分辨率缩放
_REF_H = 1080.0

# 图层 tag
_TAG_SLOT = "slot_label"
_TAG_HUD = "hud"
_TAG_HUD_BG = "hud_bg"
_TAG_ROI = "roi"
_TAG_ROI_HINT = "roi_hint"


class Overlay:
    def __init__(self, config, screen_size=None):
        self.cfg = config
        self._calibrating = False
        self._roi_visible = bool(getattr(config, "show_roi", False))
        # 校准模式下被选中的随从（-1 = 全部 7 个一起调），由主程序按数字键设置
        self._selected = 0
        self.root = tk.Tk()
        self.root.title("Hearth Height Overlay")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        # Windows：透明色键穿透
        self._key = "#010203"
        if sys.platform.startswith("win"):
            self.root.attributes("-transparentcolor", self._key)
        else:
            # 其它平台退化为窗口透明度（点击穿透需额外工具，README 已说明）
            self.root.attributes("-alpha", 0.9)
        self.root.configure(bg=self._key)

        if screen_size is None:
            # 截屏模块不可用时（例如 mss 未安装），用系统分辨率兜底，保证 HUD 仍能显示
            screen_size = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.screen_w, self.screen_h = screen_size
        self.sy = self.screen_h / _REF_H
        self.root.geometry(f"{self.screen_w}x{self.screen_h}+0+0")

        self.canvas = tk.Canvas(
            self.root, width=self.screen_w, height=self.screen_h,
            bg=self._key, highlightthickness=0, bd=0
        )
        self.canvas.pack()
        # 窗口始终保持点击穿透：校准改用键盘（数字键 / 方向键 / 滚轮），
        # 不再用鼠标拖动，因此识别框不会拦住鼠标，游戏里照常右键触发识别。
        self._click_through(True)

    def _click_through(self, enabled: bool = True):
        """Windows 下切换分层窗口的鼠标点击穿透。

        普通模式必须穿透，否则右键无法点到游戏；校准模式需要接收左键拖动，
        临时去掉 WS_EX_TRANSPARENT（仍保持 WS_EX_LAYERED + 透明色键，
        只有画出来的框和提示条会拦截鼠标，其余区域照样穿透到游戏）。
        """
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enabled:
                style |= WS_EX_TRANSPARENT
            else:
                style &= ~WS_EX_TRANSPARENT
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        except Exception as exc:  # noqa: BLE001
            # 设置失败不影响基本显示（此时覆盖层会拦截鼠标，可按退出热键关闭）
            _log.warning("覆盖层点击穿透设置失败：%r（覆盖层可能拦截鼠标）", exc)

    # ---------------- 识别区（ROI）显示与校准 ----------------
    def render_roi(self) -> None:
        """画出 7 个随从血量的识别框。

        普通模式（roi_hotkey 切换）：细线，只看不动，用来核对识别区域是否套住血量数字；
        校准模式（F5）：粗线 + 每个框标出随从序号，当前选中的那个用高亮色，
        可用 数字键 / 方向键 / 滚轮 逐个随从微调（不再用鼠标拖动）。
        """
        self.canvas.delete(_TAG_ROI)
        self.canvas.delete(_TAG_ROI_HINT)
        if not self._roi_visible:
            self.root.update_idletasks()
            return

        rects = slot_roi_rects(self.screen_w, self.screen_h)
        lw = max(2, int(round(2 * self.sy)))
        base = self.cfg.color_roi_calibrate if self._calibrating else self.cfg.color_roi
        pick = getattr(self.cfg, "color_roi_selected", "#FFFFFF")
        fs = max(11, int(round(14 * self.sy)))
        for slot in range(7):
            r = rects[slot]
            chosen = self._calibrating and self._selected in (slot, -1)
            color = pick if chosen else base
            width = (lw + max(1, int(round(self.sy)))) if chosen else lw
            wx0, wy0, wx1, wy1 = r["window"]
            self.canvas.create_rectangle(
                wx0, wy0, wx1, wy1, outline=color, width=width, tags=_TAG_ROI)
            cx, cy = r["center"]
            self.canvas.create_line(
                cx - 5 * self.sy, cy, cx + 5 * self.sy, cy,
                fill=color, width=max(1, int(self.sy)), tags=_TAG_ROI)
            if self._calibrating:
                # 框左上角标出随从序号，方便对照"该按哪个数字键"
                self.canvas.create_text(
                    wx0, wy0 - max(1, int(2 * self.sy)), text=str(slot + 1),
                    fill=color, anchor="sw",
                    font=(self.cfg.font_family, -fs, "bold"), tags=_TAG_ROI)

        if self._calibrating:
            self._render_calibration_hint()
        self.root.update_idletasks()

    def _render_calibration_hint(self) -> None:
        """校准模式顶部的操作提示（文案与离线示意图共用 layout.roi_hint_lines）。"""
        lines = roi_hint_lines(self.cfg, self._selected, self.screen_w, self.screen_h)
        fs = max(12, int(round(15 * self.sy)))
        line_h = fs * 1.35
        y = max(20, int(26 * self.sy))
        ids = []
        for i, text in enumerate(lines):
            ids.append(self.canvas.create_text(
                self.screen_w // 2, y + i * line_h, text=text, fill="#FFFFFF",
                anchor="n", font=(self.cfg.font_family, -fs, "bold"),
                tags=_TAG_ROI_HINT))
        box = self.canvas.bbox(_TAG_ROI_HINT)
        if box:
            # 深色底 + 橙边，保证在游戏画面上也看得清
            self.canvas.create_rectangle(
                box[0] - 14, box[1] - 8, box[2] + 14, box[3] + 8,
                fill="#101010", outline=self.cfg.color_roi_calibrate,
                stipple="gray50", tags=_TAG_ROI_HINT)
            for i in ids:
                self.canvas.tag_raise(i)

    def set_calibration_mode(self, on: bool) -> None:
        """进入/退出校准模式（F5）。

        校准改用键盘，不再依赖鼠标拖动，所以窗口始终保持点击穿透：
        屏幕上多出来的识别框不会拦住鼠标，游戏里照常右键触发识别。
        """
        self._calibrating = on
        self._roi_visible = True
        self.render_roi()

    @property
    def calibrating(self) -> bool:
        return self._calibrating

    @property
    def roi_visible(self) -> bool:
        return self._roi_visible

    @property
    def selected_slot(self) -> int:
        """校准模式下当前选中的随从（-1 表示 7 个一起调）。"""
        return self._selected

    def select_slot(self, slot: int) -> None:
        """选中要调节的随从并立刻重绘（框的高亮随之切换）。"""
        self._selected = int(slot)
        self.render_roi()

    def set_roi_visible(self, on: bool) -> None:
        """只切换识别框显示，不改变点击穿透（普通模式仍可正常操作游戏）。"""
        self._roi_visible = on
        self.render_roi()

    # ---------------- 随从标注 ----------------
    def render(self, slots: Dict[int, "SlotState"]) -> None:
        self.canvas.delete(_TAG_SLOT)
        # 用像素字号（tkinter 传负值），避免不同 DPI 下比例错位
        fs = max(12, int(round(self.cfg.font_size * self.sy)))
        # 行距：config 给出 1080p 像素时按分辨率缩放，否则按字号自动（约 1.35 倍）
        spacing_cfg = int(getattr(self.cfg, "label_line_spacing", 0) or 0)
        line_h = spacing_cfg * self.sy if spacing_cfg > 0 else fs * 1.35

        for slot in range(7):
            st = slots.get(slot)
            if st is None or st.height is None:
                continue

            # 识别值核对：在血量数字正上方显示识别出的生命值（橙色），
            # 便于和游戏内真实血量对比，及时发现 52 误识别成 62 这类错误。
            # 沿用上一次结果的槽（校准模式下本次没识别到）不显示识别值：
            # 那个 hp 是上一轮的，显示出来会被当成本轮读数。
            if (not st.stale) and getattr(self.cfg, "show_recognized_hp", True) \
                    and st.hp is not None:
                hx, hy, hanchor = hp_anchor(slot, self.screen_w, self.screen_h, self.cfg)
                hp_fs = max(11, int(round(getattr(self.cfg, "hp_font_size", 22) * self.sy)))
                self.canvas.create_text(
                    hx, hy, text=str(st.hp), fill=self.cfg.color_hp, anchor=hanchor,
                    font=(self.cfg.font_family, -hp_fs, "bold"), tags=_TAG_SLOT
                )

            lines = label_lines(st, self.cfg)
            lx, ly, anchor = label_anchor(slot, self.screen_w, self.screen_h, self.cfg)
            n = len(lines)
            for i, (text, color) in enumerate(lines):
                size = fs + 4 if i == 0 else fs
                yy = ly + (i - (n - 1) / 2.0) * line_h
                self.canvas.create_text(
                    lx, yy, text=text, fill=color, anchor=anchor,
                    font=(self.cfg.font_family, -size, "bold"), tags=_TAG_SLOT
                )

        self.root.update_idletasks()
        self.root.update()

    # ---------------- 状态条（HUD） ----------------
    def render_hud(self, lines: List[Tuple[str, str]], cfg) -> None:
        """绘制屏幕角落的常驻状态条；lines 为 [(文本, 颜色)]。"""
        self.canvas.delete(_TAG_HUD)
        self.canvas.delete(_TAG_HUD_BG)
        if not cfg.hud_enabled or not lines:
            self.root.update_idletasks()
            return

        fs = max(11, int(round(cfg.hud_font_size * self.sy)))
        line_h = fs * 1.4
        x, y, anchor, downward = hud_anchor(self.screen_w, self.screen_h, cfg)

        for i, (text, color) in enumerate(lines):
            yy = y + i * line_h if downward else y - (len(lines) - 1 - i) * line_h
            self.canvas.create_text(
                x, yy, text=text, fill=color, anchor=anchor,
                font=(cfg.font_family, -fs), tags=_TAG_HUD
            )

        # 深色半透明底，保证在游戏画面上仍能看清
        bbox = self.canvas.bbox(_TAG_HUD)
        if bbox:
            self.canvas.create_rectangle(
                bbox[0] - 10, bbox[1] - 6, bbox[2] + 10, bbox[3] + 6,
                fill="#000000", outline="", stipple="gray50", tags=_TAG_HUD_BG
            )
            self.canvas.tag_lower(_TAG_HUD_BG)
        self.root.update_idletasks()
        self.root.update()

    def clear(self) -> None:
        """只清除随从标注，保留常驻状态条。"""
        self.canvas.delete(_TAG_SLOT)
        self.root.update_idletasks()
        self.root.update()

    def mainloop(self):
        self.root.mainloop()
