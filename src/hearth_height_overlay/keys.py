"""键盘按键解析与热键派发（纯逻辑，不依赖 pynput / tkinter / 截屏）。

为什么不用 pynput 的 GlobalHotKeys
----------------------------------
校准模式需要一批**单键**（数字键 1-7、方向键），并且要能"按住方向键持续微调"
（依赖操作系统的自动重复）。GlobalHotKeys 把热键当成一次性的"激活"，既不好表达
连发语义，也无法在没装 pynput 的环境（例如 CI 的 Linux 沙箱）里做单元测试。
因此这里自己实现：

- ``parse_hotkey``：解析 config 里的热键字符串，语法与 pynput 一致，
  支持 ``"<ctrl>+<shift>+r"``、``"<f5>"``、``"1"``；
- ``key_name``：用属性探测（而不是 isinstance）把 pynput 的按键对象转成稳定名称，
  这样没装 pynput 也能测；
- ``HotkeyRouter``：维护"哪些键正按着"，把按键事件翻译成动作。

动作约定
--------
``press()`` 返回 ``(动作名, 参数)``，无动作返回 ``None``：

    ("reset", None)             清空覆盖层与历史
    ("quit", None)              退出程序
    ("roi_toggle", None)        显示 / 隐藏识别框
    ("calibrate_toggle", None)  进入 / 退出校准模式
    ("select", slot)            选中要调节的随从（slot = -1 表示"全部 7 个"）
    ("nudge", (dx, dy, step))   把选中的识别区平移 step 个屏幕像素

连发（按住不放）语义
--------------------
- 方向键：每次按下都返回一次微调（按住可以连续移动，这是刻意的）；
- 组合键与数字键：只在"首次按下"时返回动作，避免按住热键反复触发。
"""
from __future__ import annotations

# 修饰键的规范名
_MODIFIERS = ("ctrl", "shift", "alt", "cmd")

# pynput 在不同平台把左右修饰键报成 ctrl_l / ctrl_r 等，统一归并到基础名
_MODIFIER_ALIASES = {
    "ctrl_l": "ctrl", "ctrl_r": "ctrl", "control": "ctrl",
    "shift_l": "shift", "shift_r": "shift",
    "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "cmd_l": "cmd", "cmd_r": "cmd",
}

# 数字键 -> 随从槽位（0 表示"全部"）；只有 1-7 对应具体随从
_DIGIT_SLOTS = {"0": -1, "1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 5, "7": 6}

# 方向键 -> 屏幕坐标下的平移方向（y 正方向向下，与画面坐标一致）
_ARROW_VEC = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def _canon(name: str) -> str:
    """把按键名统一成小写规范名，并归并左右修饰键。"""
    key = str(name).strip().lower()
    if key.startswith("key."):        # 兜底：str(Key.up) == "Key.up"
        key = key[4:]
    return _MODIFIER_ALIASES.get(key, key)


def key_name(key) -> str:
    """把 pynput 的按键对象转成本模块使用的稳定名称。

    用属性探测而不是 isinstance，好处是没装 pynput 时（CI / Linux 沙箱）
    也能用假对象测试这段逻辑。
    """
    char = getattr(key, "char", None)
    if isinstance(char, str) and char:
        # 字母统一小写（Shift 只改变 char 的大小写），其余可打印字符原样返回
        return char.lower() if len(char) == 1 else char
    vk = getattr(key, "vk", None)
    if isinstance(vk, int) and 0x60 <= vk <= 0x69:
        # 小键盘数字键（VK_NUMPAD0..VK_NUMPAD9）通常没有 char
        return chr(ord("0") + vk - 0x60)
    name = getattr(key, "name", None)   # pynput 的 Key.up / Key.f5 等枚举成员
    if isinstance(name, str) and name:
        return _canon(name)
    return _canon(key)


def parse_hotkey(text) -> tuple:
    """解析热键字符串，返回 (修饰键集合, 主键名)。

    >>> parse_hotkey("<ctrl>+<shift>+r")
    (frozenset({'ctrl', 'shift'}), 'r')
    >>> parse_hotkey("<f5>")
    (frozenset(), 'f5')

    主键为 None 表示这串热键里只有修饰键（非法配置，调用方会忽略它）。
    """
    mods = set()
    main = None
    for raw in str(text).split("+"):
        token = raw.strip()
        if not token:
            continue
        if len(token) > 2 and token.startswith("<") and token.endswith(">"):
            name = _canon(token[1:-1])
        else:
            name = _canon(token)
        if name in _MODIFIERS:
            mods.add(name)
        else:
            main = name      # 取最后一个非修饰键作为主键
    return frozenset(mods), main


class HotkeyRouter:
    """把按键事件翻译成动作（不依赖 pynput，便于测试）。

    用法：监听线程里 ``router.press(key_name(key))`` 拿动作，
    ``router.release(key_name(key))`` 维护"是否还按着"的状态。
    """

    def __init__(self, cfg):
        # 组合键：修饰键集合、主键名、动作名（顺序即匹配优先级）
        self._combos = [
            (*parse_hotkey(getattr(cfg, "reset_hotkey", "")), "reset"),
            (*parse_hotkey(getattr(cfg, "quit_hotkey", "")), "quit"),
            (*parse_hotkey(getattr(cfg, "roi_hotkey", "")), "roi_toggle"),
            (*parse_hotkey(getattr(cfg, "calibrate_hotkey", "")), "calibrate_toggle"),
        ]
        self._step = max(1, int(getattr(cfg, "roi_step_px", 1)))
        self._step_fast = max(1, int(getattr(cfg, "roi_step_fast_px", 5)))
        self._held: set = set()

    @property
    def arrow_step(self) -> int:
        """方向键每一步的像素数（未按 Shift）。"""
        return self._step

    def press(self, name: str):
        """某个键按下；返回动作或 None。"""
        if not name:
            return None
        fresh = name not in self._held      # 不是系统自动重复的"再次按下"
        self._held.add(name)
        mods = frozenset(n for n in _MODIFIERS if n in self._held)

        if name in _MODIFIERS:
            return None                     # 修饰键本身不产生动作，只改状态

        # 1) 组合键：清空 / 退出 / 识别框 / 校准模式
        for combo_mods, main_key, action in self._combos:
            if not main_key or name != main_key:
                continue
            if not fresh:
                return None                 # 按住不放只算一次，不反复触发
            if combo_mods:
                if mods >= combo_mods:      # 多按了别的修饰键也照常识别，容错更好
                    return (action, None)
            elif not mods:                  # 单键热键（如 F5 / "1"）要求没有修饰键
                return (action, None)

        # 2) 单键：允许 Shift 作为加速修饰，其它修饰键一律忽略（避免误触）
        if mods - {"shift"}:
            return None
        step = self._step_fast if "shift" in mods else self._step

        vector = _ARROW_VEC.get(name)
        if vector is not None:
            # 允许连发：按住方向键可以连续微调识别区
            return ("nudge", (vector[0], vector[1], step))

        if name in _DIGIT_SLOTS and fresh:
            return ("select", _DIGIT_SLOTS[name])
        return None

    def release(self, name: str) -> None:
        """某个键抬起；忘记抬起会让热键失效，因此监听端必须成对调用。"""
        if name:
            self._held.discard(name)

    def reset(self) -> None:
        """清空按住状态（例如监听器重启后）。"""
        self._held.clear()
