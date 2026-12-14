"""屏幕捕获与鼠标回调参数解析。

- ``grab_primary_monitor``：用 mss 抓取主显示器画面，转成 OpenCV BGR。
- ``parse_click_args``：把 pynput 鼠标回调的位置参数规范成 (x, y, button, pressed)。
"""
from __future__ import annotations

import numpy as np

try:
    import mss
except Exception:  # 允许在未安装 mss 的环境（如 CI 纯识别测试）导入本模块
    mss = None


def grab_primary_monitor():
    """抓取主显示器全屏，返回 BGR ndarray 与显示器逻辑尺寸 (w, h)。"""
    if mss is None:
        raise RuntimeError("未安装 mss，无法截屏。请先 pip install mss。")
    with mss.mss() as sct:
        monitor = sct.monitors[1]  # 主显示器
        shot = sct.grab(monitor)
        img = np.array(shot)  # BGRA
        bgr = img[:, :, :3]
        return bgr, (monitor["width"], monitor["height"])


def parse_click_args(x, y, *args):
    """把 pynput 鼠标点击回调的参数规范成 ``(x, y, button, pressed)``。

    pynput 的 ``Listener`` 对回调是**按位置**传参的（见其
    ``pynput._util.AbstractListener._wrap``：``lambda *a: f(*a[:actual])``），
    形参名完全不参与匹配。官方约定的顺序是::

        on_click(x, y, button, pressed[, injected])

    （不同 pynput 版本第 5 个 ``injected`` 参数可能不存在，用 ``*args`` 收掉即可。）

    因为传参只看位置，一旦把 ``button`` 和 ``pressed`` 的形参名写反，
    ``button`` 实际会拿到布尔值，``button == Button.right`` 恒为 False，
    于是"能收到鼠标事件、却永远不触发识别"。这里用类型判别兜底：
    ``button`` 是 :class:`pynput.mouse.Button` 枚举实例，``pressed`` 一定是 ``bool``。
    无论调用方按哪种顺序书写，都能还原成规范顺序，避免按键静默失效。

    :raises ValueError: 参数不足两个（既没有 button 也没有 pressed）。
    """
    if len(args) < 2:
        raise ValueError(
            "鼠标点击回调至少需要 button 与 pressed 两个参数，实际收到 %d 个" % len(args)
        )
    first, second = args[0], args[1]
    if isinstance(first, bool):
        # 顺序被写反：第一个是 pressed，第二个才是 button
        return x, y, second, first
    return x, y, first, second
