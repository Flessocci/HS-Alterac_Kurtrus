"""热键解析与按键路由测试（纯逻辑，不依赖 pynput / tkinter / 截屏）。

运行：
    cd 项目根目录
    python tests/test_keys.py

背景
----
校准模式（默认 F5）需要「按数字键选随从、按住方向键连续微调、滚轮调大小」，
pynput 的 GlobalHotKeys 表达不了这种连发语义；因此改成普通 Listener +
keys.py 里的自实现路由。本测试用假按键对象覆盖这段逻辑：

- 组合键只触发一次（按住不放不重复触发）；
- 方向键允许连发（按住持续移动）；
- F5 / ESC 这类单键热键在按住 Ctrl 时不触发，避免误触浏览器刷新等；
- 退出键默认是 ESC，旧配置里的 Ctrl+Shift+Q 仍可用；
- 主键名与修饰键都能从 config 里改。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay.config import AppConfig
from hearth_height_overlay.keys import HotkeyRouter, key_name, parse_hotkey


class FakeCharKey:
    """模拟 pynput 的 KeyCode（普通字符键，只有 char 字段）。"""

    def __init__(self, char: str):
        self.char = char


class FakeSpecialKey:
    """模拟 pynput 的 Key 枚举成员（方向键、F5、ESC、修饰键，有 name 字段）。"""

    def __init__(self, name: str):
        self.name = name


class FakeVkKey:
    """模拟只有 vk 的小键盘数字键。"""

    def __init__(self, vk: int):
        self.char = None
        self.vk = vk


def test_parse_hotkey():
    assert parse_hotkey("<ctrl>+<shift>+r") == (frozenset({"ctrl", "shift"}), "r")
    assert parse_hotkey("<f5>") == (frozenset(), "f5")
    assert parse_hotkey("<esc>") == (frozenset(), "esc")
    assert parse_hotkey("1") == (frozenset(), "1")
    assert parse_hotkey("<ctrl>+<alt>+q") == (frozenset({"ctrl", "alt"}), "q")
    print("热键字符串解析 [OK]")


def test_key_name():
    assert key_name(FakeCharKey("R")) == "r", "字母键应统一小写"
    assert key_name(FakeSpecialKey("up")) == "up"
    assert key_name(FakeSpecialKey("left")) == "left"
    assert key_name(FakeSpecialKey("f5")) == "f5"
    assert key_name(FakeSpecialKey("esc")) == "esc", "ESC 应规范成 esc"
    assert key_name(FakeSpecialKey("ctrl_l")) == "ctrl", "左右修饰键应归并"
    assert key_name(FakeSpecialKey("shift_r")) == "shift"
    assert key_name(FakeVkKey(0x63)) == "3", "小键盘数字键应等价于普通数字键"
    assert key_name("Key.f5") == "f5", "str(Key.f5) 形式也应能解析"
    print("按键名规范化 [OK]")


def _router(**kwargs) -> HotkeyRouter:
    cfg = AppConfig(**kwargs)
    return HotkeyRouter(cfg)


def test_combo_fires_once():
    r = _router()
    assert r.press("ctrl") is None and r.press("shift") is None
    assert r.press("r") == ("reset", None)
    # 按住不放：系统自动重复会再次报 keydown，不能反复触发
    assert r.press("r") is None, "按住热键不应重复触发"
    r.release("r")
    assert r.press("r") == ("reset", None), "松手后再按应能再次触发"
    print("组合键只触发一次 [OK]")


def test_single_key_hotkey_needs_no_modifier():
    r = _router()
    assert r.press("f5") == ("calibrate_toggle", None)
    assert r.press("f5") is None
    r.release("f5")
    # 按住 Ctrl 时再按 F5（浏览器里是强制刷新）不应触发校准
    r.press("ctrl")
    assert r.press("f5") is None, "带修饰键时单键热键不应触发"
    r.release("ctrl")
    r.release("f5")
    print("单键热键（F5）不与 Ctrl 组合误触 [OK]")


def test_esc_quits():
    """退出键默认是 ESC（单键）：按住只触发一次，带修饰键时不触发。"""
    assert AppConfig().quit_hotkey == "<esc>", "退出热键默认应为 ESC"
    r = _router()
    assert r.press("esc") == ("quit", None)
    assert r.press("esc") is None, "按住 ESC 不应反复触发退出"
    r.release("esc")
    r.press("ctrl")
    assert r.press("esc") is None, "Ctrl+ESC 不应触发退出"
    r.release("ctrl")
    r.release("esc")
    assert r.press("esc") == ("quit", None), "松手后再按应能再次触发"
    print("ESC 退出热键 [OK]")


def test_old_quit_combo_still_works():
    """旧配置里的 Ctrl+Shift+Q 仍可用（热键本身可配置）。"""
    r = _router(quit_hotkey="<ctrl>+<shift>+q")
    r.press("ctrl")
    r.press("shift")
    assert r.press("q") == ("quit", None)
    r.release("q")
    r.release("shift")
    r.release("ctrl")
    print("自定义退出热键（旧配置 Ctrl+Shift+Q）仍可用 [OK]")


def test_old_calibrate_hotkey_still_works():
    r = _router(calibrate_hotkey="<ctrl>+<shift>+c")
    assert r.press("ctrl") is None and r.press("shift") is None
    assert r.press("c") == ("calibrate_toggle", None)
    print("自定义校准热键（旧配置 Ctrl+Shift+C）仍可用 [OK]")


def test_digit_select():
    r = _router()
    assert r.press("1") == ("select", 0)
    r.release("1")
    assert r.press("3") == ("select", 2)
    r.release("3")
    assert r.press("7") == ("select", 6)
    r.release("7")
    assert r.press("0") == ("select", -1), "数字键 0 表示全部"
    r.release("0")
    assert r.press("8") is None, "超出 7 个随从的数字键不应产生动作"
    r.release("8")
    assert r.press("4") == ("select", 3)
    assert r.press("4") is None, "按住数字键不应反复切换"
    r.release("4")
    print("数字键选随从 [OK]")


def test_arrow_repeat_and_shift_fast():
    r = _router()
    assert r.press("up") == ("nudge", (0, -1, 1))
    assert r.press("up") == ("nudge", (0, -1, 1)), "方向键应允许连发微调"
    r.release("up")
    assert r.press("right") == ("nudge", (1, 0, 1))
    r.release("right")
    r.press("shift")
    assert r.press("down") == ("nudge", (0, 1, 5)), "Shift+方向键应加速"
    r.release("down")
    r.release("shift")
    print("方向键连发与 Shift 加速 [OK]")


def test_step_is_configurable():
    r = _router(roi_step_px=2, roi_step_fast_px=10)
    assert r.press("left") == ("nudge", (-1, 0, 2))
    r.release("left")
    r.press("shift")
    assert r.press("left") == ("nudge", (-1, 0, 10))
    print("方向键步长可配置 [OK]")


def test_other_modifier_ignored():
    r = _router()
    r.press("ctrl")
    assert r.press("3") is None, "Ctrl+数字键不应切换随从（避免与游戏快捷键冲突）"
    assert r.press("up") is None, "Ctrl+方向键不应移动识别区"
    r.release("ctrl")
    print("其它修饰键下的单键被忽略 [OK]")


def test_roi_hotkey():
    r = _router()
    r.press("ctrl")
    r.press("shift")
    assert r.press("b") == ("roi_toggle", None)
    r.release("b")
    r.release("shift")
    r.release("ctrl")
    print("识别框热键 [OK]")


def main() -> None:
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
