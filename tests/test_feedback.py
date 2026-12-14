"""反馈中心与 HUD 的纯逻辑测试（不依赖 tkinter / 截屏）。

运行：
    cd 项目根目录
    python tests/test_feedback.py

覆盖三件事：
1. 运行状态快照的读写与原子计数（多线程不丢失）；
2. HUD 文本在各状态下的正确性（监听失败 / 识别中 / 成功 / 失败 / 诊断）；
3. HUD 锚点位置计算（四个角落）。
"""
import os
import sys
import threading

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay.config import AppConfig
from hearth_height_overlay.feedback import FeedbackHub
from hearth_height_overlay.layout import button_label, hud_anchor, hud_lines


def test_status_and_bump():
    hub = FeedbackHub()
    hub.set_status(listener_ok=True)
    assert hub.snapshot()["listener_ok"] is True

    n = 8
    threads = [threading.Thread(target=lambda: [hub.bump("trigger_count") for _ in range(200)])
               for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert hub.snapshot()["trigger_count"] == n * 200, "bump 自增不是原子操作，计数丢失"
    print("状态快照与原子计数 [OK]")


def test_hud_lines():
    cfg = AppConfig()

    status = {
        "listener_ok": None, "scanning": False, "trigger_count": 0,
        "last_time": "", "last_slots": 0, "last_elapsed_ms": 0,
        "last_error": "", "last_mouse": "", "diagnose": False,
    }
    lines = hud_lines(status, cfg)
    assert "正在启动" in lines[0][0]
    assert "就绪" in lines[1][0]
    assert lines[1][1] == cfg.color_flat
    print("HUD 启动中 [OK]")

    status.update(listener_ok=True, trigger_count=3)
    lines = hud_lines(status, cfg)
    assert "监听中" in lines[0][0] and "3" in lines[0][0]
    assert lines[0][1] == cfg.color_safe
    assert button_label(cfg.trigger_button) == "右键" and "右键" in lines[0][0]
    print("HUD 监听正常 [OK]")

    status.update(scanning=True)
    lines = hud_lines(status, cfg)
    assert "正在识别" in lines[0][0] and lines[0][1] == cfg.color_drop
    print("HUD 识别中 [OK]")

    status.update(scanning=False, last_time="12:00:01", last_slots=6, last_elapsed_ms=120)
    lines = hud_lines(status, cfg)
    assert lines[1][0].startswith("12:00:01") and "6" in lines[1][0] and "120" in lines[1][0]
    print("HUD 识别结果 [OK]")

    # 成功识别但画面里没有随从：仍带识别时刻，只是数量为 0
    status.update(last_slots=0, last_elapsed_ms=90)
    lines = hud_lines(status, cfg)
    assert "未识别到对手随从" in lines[1][0] and "90" in lines[1][0]
    print("HUD 空画面 [OK]")

    # 从未识别过（无时刻）时显示就绪提示
    status.update(last_time="")
    lines = hud_lines(status, cfg)
    assert "就绪" in lines[1][0]
    print("HUD 就绪提示 [OK]")

    status.update(listener_ok=False, listener_error="权限不足", last_error="")
    lines = hud_lines(status, cfg)
    assert "监听不可用" in lines[0][0] and "权限不足" in lines[0][0]
    assert lines[0][1] == cfg.color_warn
    print("HUD 监听失败 [OK]")

    status.update(listener_ok=True, last_error="TimeoutError")
    lines = hud_lines(status, cfg)
    assert "识别失败" in lines[1][0] and lines[1][1] == cfg.color_warn
    print("HUD 识别错误 [OK]")

    status.update(last_error="", diagnose=True, last_mouse="right @100,200")
    lines = hud_lines(status, cfg)
    assert len(lines) == 3 and "诊断" in lines[2][0] and "right @100,200" in lines[2][0]
    print("HUD 诊断行 [OK]")


def test_hud_anchor():
    cfg = AppConfig()
    w, h = 1920, 1080
    sy = h / 1080.0
    margin = cfg.hud_margin * sy

    x, y, anchor, down = hud_anchor(w, h, cfg)
    assert (x, y, anchor, down) == (margin, margin, "nw", True)

    cfg.hud_corner = "top-right"
    x, y, anchor, down = hud_anchor(w, h, cfg)
    assert x == w - margin and y == margin and anchor == "ne" and down is True

    cfg.hud_corner = "bottom-left"
    x, y, anchor, down = hud_anchor(w, h, cfg)
    assert x == margin and y == h - margin and anchor == "sw" and down is False

    cfg.hud_corner = "bottom-right"
    x, y, anchor, down = hud_anchor(w, h, cfg)
    assert x == w - margin and y == h - margin and anchor == "se" and down is False

    # 非法值回退到左上角
    cfg.hud_corner = "middle"
    x, y, anchor, down = hud_anchor(w, h, cfg)
    assert (x, y, anchor) == (margin, margin, "nw")
    print("HUD 锚点 [OK]")


def main():
    test_status_and_bump()
    test_hud_lines()
    test_hud_anchor()
    print("\n反馈与 HUD 测试全部通过 [OK]")


if __name__ == "__main__":
    main()
