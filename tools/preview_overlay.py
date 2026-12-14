"""把覆盖层标注离线渲染到一张真实截图上，用于核对识别与布局，无需进入游戏。

用法：
    python tools/preview_overlay.py screenshots/sample3.png docs/preview_sample3.png

可选：
    --prev screenshots/sample1.png   提供上一轮截图，用于渲染 ↓N / ↑N 变化量；
                                     不提供时按“首次识别”只显示高度。
    --config config.json             指定配置（颜色、警戒高度、偏移、识别值开关等）。
    --roi                            同时画出 7 个血量识别框，核对识别区域是否对准。
    --calibrate N                    按校准模式样式画识别框（N=1..7 选中该随从、0=全部），
                                     用于核对逐随从对齐的效果。
    --basis                          演示“进入校准模式时回退到上一轮结果”的显示效果：
                                     先把 --prev 当第一轮、当前图当第二轮，再把状态退回到
                                     上一轮，各槽第二行显示紫色「基准」。配合 --prev 使用。

渲染几何与 src/hearth_height_overlay/layout.py 完全一致，预览所见即实机所得。
文字一律用 Pillow 绘制，因此中文（“基准”“未识别”）也能正确显示。
"""
from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hearth_height_overlay.config import AppConfig, resource_path  # noqa: E402
from hearth_height_overlay.height_table import HeightTable  # noqa: E402
from hearth_height_overlay.layout import (  # noqa: E402
    hp_anchor,
    label_anchor,
    label_lines,
    roi_hint_lines,
)
from hearth_height_overlay.recognizer import (  # noqa: E402
    DigitRecognizer,
    HpRecognizer,
    set_calibration,
    slot_roi_rects,
)
from hearth_height_overlay.state import HeightState  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _hex_bgr(hex_color: str):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return b, g, r


def _hex_rgb(hex_color: str):
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


# 找得到的中文字体（Windows 用户机器上优先用程序配置的字体）
_CJK_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)


def _cjk_font(size: int, family: str = None):
    """挑一个能画中文的字体：先试程序配置的字体，再退到常见系统字体。

    OpenCV 的 putText 画不出中文，所以文字统一改用 Pillow 绘制。
    """
    from PIL import ImageFont

    for name in (family, "Microsoft YaHei UI", "Microsoft YaHei", "SimHei"):
        if not name:
            continue
        try:
            return ImageFont.truetype(name, size)
        except Exception:  # noqa: BLE001
            pass
    for path in _CJK_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            pass
    return ImageFont.load_default()


def _draw_lines(bgr, anchor, lines, font_scale, thickness, line_gap):
    """在 (x, y, anchor) 处绘制多行文字（Pillow，支持中文），返回新图像。

    ``font_scale`` 沿用旧的“OpenCV 比例”语义（约等于 字号/26），内部换算成像素字号，
    观感与实机覆盖层一致；``thickness`` 保留仅为兼容调用处，描边宽度固定。
    """
    from PIL import Image, ImageDraw

    x, y, anc = anchor
    size = max(10, int(round(26 * font_scale)))
    font = _cjk_font(size)
    gap = max(0, int(round(line_gap)))

    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(img)
    widths, heights = [], []
    for text, _ in lines:
        box = draw.textbbox((0, 0), text, font=font)
        widths.append(box[2] - box[0])
        heights.append(box[3] - box[1])
    block_h = sum(heights) + gap * (len(lines) - 1)
    y_top = y - block_h / 2.0
    for i, (text, color) in enumerate(lines):
        if anc.endswith("e"):
            tx = x - widths[i]
        elif anc.endswith("w"):
            tx = x
        else:
            tx = x - widths[i] / 2.0
        draw.text((tx, y_top), text, font=font, fill=_hex_rgb(color),
                  stroke_width=2, stroke_fill=(0, 0, 0))
        y_top += heights[i] + gap
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def _draw_hint_bar(bgr, center_x: int, top_y: int, lines, size: int,
                   outline_bgr, family: str) -> np.ndarray:
    """在图片顶部画校准模式提示条（深色底 + 彩边 + 白色中文），返回新图像。"""
    from PIL import Image, ImageDraw

    font = _cjk_font(size, family)
    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGB")
    probe = ImageDraw.Draw(img)
    widths = []
    for text in lines:
        box = probe.textbbox((0, 0), text, font=font)
        widths.append(box[2] - box[0])
    widest = max(widths) if widths else 0
    line_h = int(round(size * 1.35))
    x0 = int(center_x - widest / 2) - 14
    x1 = int(center_x + widest / 2) + 14
    y0 = int(top_y) - 8
    y1 = y0 + line_h * len(lines) + 8

    rgba = img.convert("RGBA")
    layer = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rectangle(
        [x0, y0, x1, y1], fill=(16, 16, 16, 205),
        outline=tuple(reversed(outline_bgr)) + (255,))
    img = Image.alpha_composite(rgba, layer).convert("RGB")

    draw = ImageDraw.Draw(img)
    for i, text in enumerate(lines):
        box = draw.textbbox((0, 0), text, font=font)
        draw.text((int(center_x - (box[2] - box[0]) / 2), y0 + 4 + i * line_h),
                  text, font=font, fill=(255, 255, 255),
                  stroke_width=2, stroke_fill=(0, 0, 0))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def render(image_path: str, output_path: str, cfg: AppConfig,
           prev_path: str | None = None, draw_roi: bool = False,
           calibrate: int | None = None, basis: bool = False) -> None:
    set_calibration(getattr(cfg, "roi_offset_x", 0.0), getattr(cfg, "roi_offset_y", 0.0),
                    getattr(cfg, "roi_slot_offset_x", None),
                    getattr(cfg, "roi_slot_offset_y", None),
                    getattr(cfg, "roi_slot_scale", None))
    table = HeightTable.load(resource_path(cfg.table_file))
    dr = DigitRecognizer.load(resource_path(cfg.builtin_template_file))
    learned = resource_path(cfg.learned_template_file)
    if os.path.exists(learned):
        dr.add_glyphs(DigitRecognizer.load(learned).templates)
    rec = HpRecognizer(dr, valid_hp=table.valid_hp,
                       use_green=getattr(cfg, "color_green", True),
                       use_white=getattr(cfg, "color_white", True),
                       use_red=getattr(cfg, "color_red", False),
                       min_area=getattr(cfg, "component_min_area", 60),
                       wide_ratio=getattr(cfg, "max_glyph_width_ratio", 0.95))

    state = HeightState(table)
    if prev_path:
        prev = cv2.imread(prev_path)
        prev_map = {r.slot: r.hp for r in rec.read_screen(prev)}
        state.update(prev_map)

    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"读不到图片：{image_path}")
    h, w = bgr.shape[:2]
    readings = rec.read_screen(bgr)
    slots = state.update({r.slot: r.hp for r in readings}, keep_previous_on_miss=True)

    if basis:
        # 演示“进入校准模式时回退到上一轮结果”：把状态退到上一轮，各槽第二行显示紫色「基准」。
        if not state.enter_calibration():
            print("提示：未能演示基准回退（缺少上一轮结果），请用 --prev 指定上一轮截图")
        slots = state.slots

    sy = h / 1080.0

    if draw_roi or calibrate is not None:
        # calibrate=None：普通"只看"样式（青色细框）；
        # calibrate=1..7：校准模式下选中第 N 个随从（橙色框 + 序号 + 白色高亮 + 顶部提示条）；
        # calibrate=0：校准模式下选中"全部"。画法与实机覆盖层保持一致。
        roi_color = _hex_bgr(getattr(cfg, "color_roi", "#22D3EE"))
        cal_color = _hex_bgr(getattr(cfg, "color_roi_calibrate", "#F97316"))
        pick_color = _hex_bgr(getattr(cfg, "color_roi_selected", "#FFFFFF"))
        lw = max(1, round(2 * sy))
        rects = slot_roi_rects(w, h)
        for s in range(7):
            if calibrate is None:
                color, width = roi_color, lw
            else:
                chosen = calibrate in (0, s + 1)
                color = pick_color if chosen else cal_color
                width = lw + 1 if chosen else lw
            wx0, wy0, wx1, wy1 = rects[s]["window"]
            cv2.rectangle(bgr, (wx0, wy0), (wx1, wy1), color, width)
            cx, cy = rects[s]["center"]
            cv2.line(bgr, (cx - 5, cy), (cx + 5, cy), color, 1)
            if calibrate is not None:
                # 框左上角标出随从序号，方便对照"该按哪个数字键"
                cv2.putText(bgr, str(s + 1), (wx0 + 2, max(12, wy0 - 4)),
                            cv2.FONT_HERSHEY_SIMPLEX, max(0.4, 0.7 * sy), color,
                            max(1, round(2 * sy)), cv2.LINE_AA)
        if calibrate is not None:
            # 校准模式的顶部提示条：文案与实机完全一致（见 layout.roi_hint_lines）
            lines = roi_hint_lines(cfg, (calibrate - 1) if calibrate else -1, w, h)
            bgr = _draw_hint_bar(bgr, w // 2, max(18, int(26 * sy)), lines,
                                 max(12, int(round(15 * sy))), cal_color,
                                 getattr(cfg, "font_family", "Microsoft YaHei UI"))

    font_scale = max(0.5, cfg.font_size / 26.0 * sy)
    thickness = max(1, round(2 * sy))
    line_gap = (cfg.label_line_spacing if cfg.label_line_spacing > 0
                else cfg.font_size * 0.35) * sy

    for slot in range(7):
        st = slots[slot]
        if st.height is None or readings[slot].confidence < cfg.min_confidence:
            continue
        # 血量上方：识别到的生命值（橙色核对数字）；沿用上一次结果的槽不显示，避免误当本轮读数
        if (not getattr(st, "stale", False)) and getattr(cfg, "show_recognized_hp", True) \
                and st.hp is not None:
            hx, hy, hanc = hp_anchor(slot, w, h, cfg)
            hp_scale = max(0.5, getattr(cfg, "hp_font_size", 22) / 26.0 * sy)
            bgr = _draw_lines(bgr, (hx, hy, hanc[0]), [(str(st.hp), cfg.color_hp)],
                              hp_scale, thickness, 0)
        # 血量一侧：高度 + 变化量（或「基准」/「未识别」）
        ax, ay, aanc = label_anchor(slot, w, h, cfg)
        bgr = _draw_lines(bgr, (ax, ay, aanc), label_lines(st, cfg),
                          font_scale, thickness, line_gap)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    cv2.imwrite(output_path, bgr)
    print(f"预览已生成：{output_path}（{w}x{h}）")
    for slot in range(7):
        st = slots[slot]
        if st.height is not None:
            if getattr(st, "stale", False):
                tag = "（沿用上一次结果）"
            elif getattr(st, "basis", False):
                tag = "（校准基准：上一轮结果）"
            else:
                tag = ""
            print(f"  槽{slot + 1}: 识别HP={st.hp:<3} 高度={st.height}{tag}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="离线渲染炉石高度覆盖层预览")
    ap.add_argument("image", help="要渲染的截图")
    ap.add_argument("output", nargs="?", default="docs/preview.png", help="输出图片路径")
    ap.add_argument("--prev", default=None, help="上一轮截图（用于显示变化量）")
    ap.add_argument("--config", default=None, help="config.json 路径")
    ap.add_argument("--roi", action="store_true", help="同时画出 7 个血量识别框")
    ap.add_argument("--calibrate", type=int, default=None, metavar="N",
                    help="按校准模式样式画识别框：N=1..7 选中该随从，0=全部")
    ap.add_argument("--basis", action="store_true",
                    help="演示进入校准模式时回退到上一轮结果（第二行紫色「基准」，需配合 --prev）")
    args = ap.parse_args()

    cfg = AppConfig.load(args.config) if args.config and os.path.exists(args.config) else AppConfig()
    render(args.image, args.output, cfg, args.prev, draw_roi=args.roi,
           calibrate=args.calibrate, basis=args.basis)


if __name__ == "__main__":
    main()
