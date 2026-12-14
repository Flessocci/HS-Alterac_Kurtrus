"""标注位置偏移与行距配置的回归测试。

覆盖 config.json 中与「显示位置」相关的可调参数：
    label_side / label_gap / overlay_offset_x / overlay_offset_y / label_line_spacing

运行：
    cd 项目根目录
    python tests/test_layout.py
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay.config import AppConfig
from hearth_height_overlay.layout import hp_anchor, label_anchor, slot_anchor


def _assert_close(a, b, tol=1e-6, msg=""):
    assert abs(a - b) <= tol, "[%s] %r != %r" % (msg, a, b)


def test_default_position():
    cfg = AppConfig()
    x, y, anchor = label_anchor(0, 1920, 1080, cfg)
    cx, cy = slot_anchor(0, 1920, 1080)
    assert cfg.label_side == "left"
    _assert_close(x, cx - cfg.label_gap, msg="默认横向位置")
    _assert_close(y, cy, msg="默认纵向位置")
    assert anchor == "e"


def test_side_right():
    cfg = AppConfig()
    cfg.label_side = "right"
    x, y, anchor = label_anchor(2, 1920, 1080, cfg)
    cx, _ = slot_anchor(2, 1920, 1080)
    _assert_close(x, cx + cfg.label_gap, msg="右侧横向位置")
    assert anchor == "w"


def test_offset_translates():
    """1080p 基准下 offset_x / offset_y 为 1:1 平移，且支持负值。"""
    cfg = AppConfig()
    base_x, base_y, anchor = label_anchor(3, 1920, 1080, cfg)
    cfg.overlay_offset_x = 25
    cfg.overlay_offset_y = -18
    x, y, anchor2 = label_anchor(3, 1920, 1080, cfg)
    assert anchor2 == anchor
    _assert_close(x, base_x + 25, msg="offset_x 平移")
    _assert_close(y, base_y - 18, msg="offset_y 平移")


def test_offset_scales_with_resolution():
    """横向偏移按宽度缩放、纵向按高度缩放：21:9（2560x1080）下 sx=1.333、sy=1.0。"""
    cfg = AppConfig()
    cfg.overlay_offset_x = 30
    cfg.overlay_offset_y = 20
    cfg.label_gap = 42
    x, y, _ = label_anchor(1, 2560, 1080, cfg)
    cx, cy = slot_anchor(1, 2560, 1080)
    sx = 2560 / 1920.0
    sy = 1080 / 1080.0
    _assert_close(x, cx - 42 * sy + 30 * sx, msg="超宽屏 offset_x 缩放")
    _assert_close(y, cy + 20 * sy, msg="超宽屏 offset_y 缩放")


def test_line_spacing_config():
    cfg = AppConfig()
    assert cfg.label_line_spacing == 0, "默认行距应为 0（按字号自动）"
    cfg.label_line_spacing = 40
    assert cfg.label_line_spacing == 40


def test_hp_anchor_default_above_blood():
    """识别生命值默认显示在血量数字正上方、水平居中。"""
    cfg = AppConfig()
    assert cfg.show_recognized_hp is True
    hx, hy, hanchor = hp_anchor(2, 1920, 1080, cfg)
    cx, cy = slot_anchor(2, 1920, 1080)
    _assert_close(hx, cx, msg="识别值水平居中于血量")
    _assert_close(hy, cy + cfg.hp_overlay_offset_y, msg="识别值默认在血量上方")
    assert hy < cy, "默认纵向偏移应为负（在血量上方）"
    assert hanchor == "center"


def test_hp_anchor_offset_scales():
    """识别值纵向偏移按屏幕高度缩放。"""
    cfg = AppConfig()
    cfg.hp_overlay_offset_y = -60
    hx, hy, _ = hp_anchor(0, 1920, 1440, cfg)
    cx, cy = slot_anchor(0, 1920, 1440)
    sy = 1440 / 1080.0
    _assert_close(hy, cy - 60 * sy, msg="2K 屏识别值偏移缩放")
    _assert_close(hx, cx, msg="2K 屏识别值仍水平居中")


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("[OK] %s" % fn.__name__)
        except AssertionError as exc:
            failed += 1
            print("[FAIL] %s: %s" % (fn.__name__, exc))
    print("\n" + ("全部通过 [OK]" if not failed else "%d 项失败 [FAIL]" % failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
