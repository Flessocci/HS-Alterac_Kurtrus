"""Hearth Height Overlay —— 主程序。

工作流
======
1. 启动时加载高度数据表、内置模板 + 用户自学习模板、配置，并初始化日志与反馈；
2. 全局鼠标右键（可配置）触发一次全屏识别；
3. 识别 7 个对手随从槽位的生命值 -> 查高度表 -> 跟踪变化；
4. 在透明置顶覆盖层上，在每个随从血量数字一侧、与血量同高显示两行：
       第一行：当前高度（低于警戒红色，否则蓝色）
       第二行：相比上一次的变化提示（下降 ↓N 黄色、上升 ↑N 绿色、不变 ~~；
               首次识别只显示高度）；
5. 屏幕角落常驻状态条（HUD）：监听状态、触发次数、最近识别结果与耗时，
   让"右键有没有被收到、识别有没有成功"始终看得见。

反馈渠道（三处互补）
--------------------
- 控制台：源码运行 / 控制台版 exe 直接可见；
- 日志文件：logs/hearth-height-overlay-YYYYMMDD.log，可事后排查；
- 覆盖层 HUD：屏幕上常驻的状态条，不依赖控制台。

线程模型（重要）
----------------
pynput 的回调运行在监听线程，而 tkinter 只能在主线程操作。因此回调只做两件事：
写入线程安全的运行状态、把事件放进队列；所有界面更新与识别调度都由主线程
通过 ``root.after`` 轮询队列完成。这样避免了跨线程操作界面导致的"点了没反应"。

按右键没反应怎么排查
--------------------
- 用 ``--diagnose`` 启动（或把 config.json 的 "debug" 设为 true）：
  程序会记录每一次鼠标事件到控制台与日志；
- 若右键后 HUD 的"已触发"次数增加但结果没出现，说明监听正常、问题在识别环节；
- 若 HUD 与日志都毫无反应，通常是权限或安全软件拦截了全局键鼠钩子，
  请尝试以管理员身份运行本程序。

热键
----
- 鼠标右键（默认）：立即识别一次
- Ctrl+Shift+B：显示/隐藏 7 个血量识别框（核对识别区域是否对准血量数字）
- F5：进入/退出校准模式。进入后识别框变橙、每个框左上角标出随从序号，可逐个随从
  微调识别区，调完再按 F5 退出并自动写入 config.json（跨分辨率按比例生效）：
    * 数字键 1-7：选中某个随从的识别区（0 = 全部 7 个一起调）
    * 方向键：把选中的识别区平移 1 像素（按住 Shift 一次 5 像素）
    * 滚轮：把选中的识别区放大 / 缩小
  同一个数字在自己机器上"时而 1 时而 7""时而 5 时而 3"，通常就是识别框只差
  1 个像素压在了数字笔画边缘，用方向键逐像素对上即可稳定。
  进入校准的那一刻，基准会回退到**上一轮**识别结果（第二行紫色"基准"），接下来的
  识别结果与它比较升降——免得拿刚这轮可疑读数当基准，调准前后看不出落差。
- Ctrl+Shift+R：清空覆盖层标注与历史（随从大改、换场后用）
- ESC：退出

命令行
------
    python run.py               正常使用
    python run.py --diagnose    诊断模式（记录每个鼠标事件，验证钩子是否生效）
    python run.py --dump-table  打印完整的「生命值 -> 高度」映射表后退出（核对数据表）
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time

# 兼容两种启动方式：包导入（run.py / PyInstaller 冻结）与直接运行本文件
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from calibration import nudge_slot, scale_slot, slot_summary
    from config import AppConfig, resource_path
    from feedback import hub
    from height_table import HeightTable
    from capture import parse_click_args
    from keys import HotkeyRouter, key_name
    from recognizer import DigitRecognizer, HpRecognizer, set_calibration
    from state import HeightState
else:
    from .calibration import nudge_slot, scale_slot, slot_summary
    from .config import AppConfig, resource_path
    from .feedback import hub
    from .height_table import HeightTable
    from .capture import parse_click_args
    from .keys import HotkeyRouter, key_name
    from .recognizer import DigitRecognizer, HpRecognizer, set_calibration
    from .state import HeightState


# ---------------- 路径与运行环境 ----------------

def _base_dir() -> str:
    """程序数据目录：冻结后是 exe 所在目录，源码模式是项目根目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _user_assets_dir() -> str:
    """打包成单 exe 后，内置资源在临时目录只读；用户数据放在同级 assets/。"""
    return os.path.join(_base_dir(), "assets")


def _package_version() -> str:
    try:
        from . import __version__  # type: ignore
        return __version__
    except Exception:  # noqa: BLE001
        pass
    try:
        import __init__ as pkg  # noqa: F401  直接运行 main.py 时的兜底
        return getattr(pkg, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


def _make_console_safe() -> None:
    """让控制台输出遇到无法编码的字符时降级为 "?"，而不是抛异常中断程序。

    在代码页与中文不匹配的控制台（例如英文版 Windows）里，print 中文会触发
    UnicodeEncodeError；把输出流的 errors 改成 replace 即可避免崩溃。
    无控制台的打包方式下 sys.stdout 可能为 None，此时直接跳过。
    中文控制台下中文仍正常显示，行为不受影响。
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _key_label(hotkey: str) -> str:
    """把热键字符串转成日志里好读的形式：<ctrl>+<shift>+r -> Ctrl+Shift+R。"""
    pretty = {"ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "cmd": "Win",
              "esc": "ESC", "enter": "Enter", "space": "空格", "tab": "Tab"}
    parts = []
    for raw in str(hotkey).split("+"):
        token = raw.strip()
        if not token:
            continue
        if len(token) > 2 and token.startswith("<") and token.endswith(">"):
            token = token[1:-1]
        parts.append(pretty.get(token.lower(), token.upper()))
    return "+".join(parts)


def _enable_dpi_awareness() -> None:
    """声明 Per-Monitor DPI 感知，避免高 DPI 缩放下截屏坐标与游戏画面错位。"""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor
        except Exception:  # noqa: BLE001
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass


def load_recognizer(cfg: AppConfig) -> HpRecognizer:
    # 内置出厂模板
    builtin_path = resource_path(cfg.builtin_template_file)
    if os.path.exists(builtin_path):
        dr = DigitRecognizer.load(builtin_path)
    else:
        dr = DigitRecognizer()
        hub.warning("找不到内置模板：%s，识别率会下降。" % builtin_path)

    # 叠加用户自学习模板（与程序同级 assets 目录，可写）
    learned_path = os.path.join(_user_assets_dir(), cfg.learned_template_file)
    if os.path.exists(learned_path):
        learned = DigitRecognizer.load(learned_path)
        dr.add_glyphs({d: learned.templates[d] for d in learned.templates})
        hub.info("已叠加用户自学习模板：%s" % learned_path)
    return dr


# ---------------- 主流程 ----------------

def main() -> None:
    argv = sys.argv[1:]
    diagnose_cli = any(a in ("--diagnose", "--debug", "-d") for a in argv)
    dump_table_cli = any(a in ("--dump-table", "--table", "-t") for a in argv)

    _make_console_safe()
    _enable_dpi_awareness()

    base = _base_dir()
    cfg_path = os.path.join(base, "config.json")
    cfg = AppConfig.load(cfg_path)
    if diagnose_cli:
        cfg.debug = True
    # 应用已保存的识别区校准（整体偏移 + 每个随从各自的偏移与缩放；
    # 识别切分、识别框、覆盖层标注共用这一份几何）
    set_calibration(
        getattr(cfg, "roi_offset_x", 0.0), getattr(cfg, "roi_offset_y", 0.0),
        getattr(cfg, "roi_slot_offset_x", None),
        getattr(cfg, "roi_slot_offset_y", None),
        getattr(cfg, "roi_slot_scale", None),
    )

    log_path = hub.setup_logging(os.path.join(base, "logs"), console=True, debug=cfg.debug)

    # --dump-table：打印完整的「生命值 -> 高度」映射后退出，便于核对数据表读取是否正确。
    # 放在界面依赖导入之前，因此不需要 tkinter，也能在没有桌面环境的机器上直接运行。
    if dump_table_cli:
        table = HeightTable.load(resource_path(cfg.table_file))
        hub.info("—— 生命值高度映射表（核对用） ——")
        for line in table.describe_lines():
            hub.info("  " + line)
        hub.info("—— 映射表结束 ——")
        return

    try:
        from .capture import grab_primary_monitor
        from .overlay import Overlay
        from .layout import button_label, hud_lines
    except ImportError:
        from capture import grab_primary_monitor  # type: ignore
        from overlay import Overlay  # type: ignore
        from layout import button_label, hud_lines  # type: ignore

    version = _package_version()
    button = button_label(cfg.trigger_button)

    hub.set_status(diagnose=bool(cfg.debug), log_path=log_path)
    hub.info("=" * 58)
    hub.info("Hearth Height Overlay v%s 启动" % version)
    hub.info("程序目录：%s" % base)
    hub.info("日志文件：%s" % (log_path or "（不可写，仅控制台）"))
    hub.info("触发键：鼠标%s    重置：%s    退出：%s"
             % (button, _key_label(cfg.reset_hotkey), _key_label(cfg.quit_hotkey)))
    hub.info("识别框：%s（切换显示）  %s（校准模式：数字键选随从 / 方向键微调 / 滚轮缩放）"
             % (_key_label(getattr(cfg, "roi_hotkey", "<ctrl>+<shift>+b")),
                _key_label(getattr(cfg, "calibrate_hotkey", "<f5>"))))
    hub.info("警戒高度：%d    HUD：%s（%s）    调试模式：%s"
             % (cfg.warn_height, "开启" if cfg.hud_enabled else "关闭", cfg.hud_corner,
                "开启" if cfg.debug else "关闭"))

    # 数据表与识别器
    table_path = resource_path(cfg.table_file)
    table = HeightTable.load(table_path)
    hub.info("高度表：" + table.summary())

    dr = load_recognizer(cfg)
    hub.info("模板库覆盖数字 %d 个（0-9）。" % dr.digit_count())
    hp_recognizer = HpRecognizer(
        dr, valid_hp=table.valid_hp,
        use_green=getattr(cfg, "color_green", True),
        use_white=getattr(cfg, "color_white", True),
        use_red=getattr(cfg, "color_red", False),
        min_area=getattr(cfg, "component_min_area", 60),
        wide_ratio=getattr(cfg, "max_glyph_width_ratio", 0.95),
    )
    state = HeightState(table)

    # 屏幕尺寸（截屏失败不致命：识别时会重试，覆盖层用系统分辨率兜底）
    screen_size = None
    try:
        _, screen_size = grab_primary_monitor()
        hub.info("主显示器分辨率：%dx%d" % (screen_size[0], screen_size[1]))
    except Exception as exc:  # noqa: BLE001
        hub.warning("截屏初始化异常：%r（覆盖层改用系统分辨率，识别时仍会重试）" % (exc,))

    # 覆盖层（必须在主线程创建 Tk）
    overlay = Overlay(cfg, screen_size)
    if getattr(cfg, "show_roi", False):
        overlay.set_roi_visible(True)

    # 校准改动待落盘：连按方向键 / 滚轮时不必每一下都写文件（pump 里延迟落盘）
    dirty = {"pending": False, "since": 0.0}

    def sync_calibration(save: bool = False) -> None:
        """把 config 里的校准同步给识别几何与识别框，必要时落盘。

        识别切分与识别框共用同一份几何，所以每次调整后两边立刻生效，
        随后的右键识别马上就用新位置。
        """
        set_calibration(
            cfg.roi_offset_x, cfg.roi_offset_y,
            cfg.roi_slot_offset_x, cfg.roi_slot_offset_y, cfg.roi_slot_scale)
        overlay.render_roi()
        if save:
            dirty["pending"] = False
            try:
                cfg.save(cfg_path)
            except Exception as exc:  # noqa: BLE001
                hub.error("识别区校准保存失败：%r（本次运行仍生效）" % (exc,))
        else:
            dirty["pending"] = True
            dirty["since"] = time.time()

    def save_calibration() -> None:
        """把待落盘的校准写进 config.json（退出校准模式 / 退出程序时调用）。"""
        if dirty["pending"]:
            sync_calibration(save=True)

    # ---------------- 事件队列与主线程轮询 ----------------
    events: "queue.Queue[tuple]" = queue.Queue()
    busy = threading.Event()          # 同一时刻只跑一次识别
    hud_sig = {"value": None}         # 上一次 HUD 内容，避免无意义重绘

    def enqueue(kind: str, payload=None) -> None:
        events.put((kind, payload))

    # 校准操作只在校准模式下生效：非校准模式下第一次按到就提醒一次，之后静默，
    # 避免按住方向键连发时把日志刷爆
    hint_once = {"shown": False}

    def calibration_hint_once() -> None:
        if hint_once["shown"]:
            return
        hint_once["shown"] = True
        hub.warning("数字键 / 方向键 / 滚轮只在【校准模式】下调节识别区："
                    "请先按 %s 进入校准模式。"
                    % _key_label(getattr(cfg, "calibrate_hotkey", "<f5>")))

    def slot_label(slot: int) -> str:
        return "全部 7 个随从" if slot < 0 else "随从 %d" % (slot + 1)

    def render_hud(force: bool = False) -> None:
        if not cfg.hud_enabled:
            return
        try:
            lines = hud_lines(hub.snapshot(), cfg)
        except Exception as exc:  # noqa: BLE001
            lines = [("HUD 渲染异常：%r" % (exc,), cfg.color_warn)]
        sig = tuple(lines)
        if not force and sig == hud_sig["value"]:
            return
        hud_sig["value"] = sig
        overlay.render_hud(lines, cfg)

    # ---------------- 识别（后台线程） ----------------
    def scan_worker(keep_on_miss: bool = False) -> None:
        t0 = time.perf_counter()
        try:
            bgr, _ = grab_primary_monitor()
            readings = hp_recognizer.read_screen(bgr)
            hp_by_slot = {
                r.slot: r.hp for r in readings
                if r.hp is not None and r.confidence >= cfg.min_confidence
            }
            # 校准模式（keep_on_miss）下：本次没识别到的槽沿用上一次结果，
            # 反复识别时升降对比始终有效，不会因为某次没读出数字就断链。
            slots = state.update(hp_by_slot, keep_previous_on_miss=keep_on_miss)
            found = sum(1 for r in readings if r.hp is not None)
            stale_count = sum(1 for s in slots.values() if s.stale)
            summary = "  ".join(
                "[槽%d] HP=%s 高=%s%s" % (
                    r.slot + 1, r.hp, state.slots[r.slot].height,
                    "（沿用上次）" if state.slots[r.slot].stale else "")
                for r in readings if r.hp is not None
            )
            enqueue("scan_ok", {
                "slots": slots,
                "found": found,
                "stale": stale_count,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "summary": summary,
            })
        except Exception as exc:  # noqa: BLE001
            hub.exception("识别过程出错")
            enqueue("scan_err", repr(exc))
        finally:
            busy.clear()

    def start_scan(reason: str) -> None:
        if busy.is_set():
            hub.warning("上一次识别尚未完成，本次触发已忽略。")
            return
        busy.set()
        count = hub.bump("trigger_count")
        # 校准模式：本次没识别到的随从沿用上一次结果（保持升降对比不断链）
        keep_on_miss = bool(overlay.calibrating)
        hub.set_status(phase="scanning", scanning=True, last_error="")
        hub.info("第 %d 次触发（%s）-> 开始识别…%s"
                 % (count, reason,
                    "（校准模式：未识别到的随从沿用上一次结果）" if keep_on_miss else ""))
        threading.Thread(target=scan_worker, args=(keep_on_miss,), daemon=True).start()

    # ---------------- 主线程事件处理 ----------------
    def handle(kind: str, payload) -> None:
        if kind == "trigger":
            name, x, y = payload
            hub.set_status(last_mouse="%s @%d,%d" % (name, int(x), int(y)))
            start_scan("鼠标%s" % name)
        elif kind == "mouse_any":
            name, x, y, pressed = payload
            hub.set_status(last_mouse="%s %s @%d,%d"
                           % (name, "按下" if pressed else "抬起", int(x), int(y)))
            hub.debug("鼠标事件：%s %s at (%d, %d)"
                      % (name, "down" if pressed else "up", int(x), int(y)))
        elif kind == "scan_ok":
            overlay.render(payload["slots"])
            hub.set_status(
                phase="ok", scanning=False, last_error="",
                last_time=time.strftime("%H:%M:%S"),
                last_slots=payload["found"],
                last_elapsed_ms=payload["elapsed_ms"],
                last_summary=payload["summary"],
            )
            hub.info("识别完成：%d 个随从 · %d ms" % (payload["found"], payload["elapsed_ms"]))
            hub.info("  " + payload["summary"] if payload["summary"]
                     else "  本次未识别到随从（画面中可能没有对手随从）")
        elif kind == "scan_err":
            hub.set_status(phase="error", scanning=False, last_error=str(payload))
            hub.error("识别失败：%s" % payload)
        elif kind == "reset":
            state.reset()
            overlay.clear()
            hub.set_status(last_time="", last_slots=0, last_elapsed_ms=0, last_summary="")
            hub.info("已清空覆盖层标注与历史。")
        elif kind == "quit":
            save_calibration()          # 退出前把校准改动落盘
            hub.info("收到退出请求，正在关闭…")
            overlay.root.destroy()
        elif kind == "roi_toggle":
            on = not overlay.roi_visible
            overlay.set_roi_visible(on)
            cfg.show_roi = on
            try:
                cfg.save(cfg_path)
            except Exception:  # noqa: BLE001
                pass
            hub.info("识别区显示：%s" % ("开" if on else "关"))
        elif kind == "calibrate_toggle":
            turn_on = not overlay.calibrating
            overlay.set_calibration_mode(turn_on)
            if turn_on:
                overlay.select_slot(0)
                state.clear_stale()
                # 基准回退：把状态退到"本轮识别之前"（= 上一轮的结果）。校准的起因
                # 通常就是刚这轮读数可疑，基准取上一轮，调准后的新读数才看得出落差。
                rolled = state.enter_calibration()
                overlay.render(state.slots)
                hub.info("进入校准模式（逐个随从微调识别区）：数字键 1-7 选随从（0=全部），"
                         "方向键微调 %d 像素（按住 Shift %d 像素），滚轮缩放大小；"
                         "再按 %s 退出并保存。"
                         % (int(getattr(cfg, "roi_step_px", 1)),
                            int(getattr(cfg, "roi_step_fast_px", 5)),
                            _key_label(getattr(cfg, "calibrate_hotkey", "<f5>"))))
                if rolled:
                    hub.info("校准基准：已回退到上一轮识别结果（第二行紫色「基准」），"
                             "接下来识别出的结果会与它比较升降。")
                else:
                    hub.info("校准基准：此前只识别过一轮或尚未识别，没有上一轮可退，"
                             "沿用当前结果作基准。")
                hub.info("提示：识别框左上角的序号就是对应的数字键，白色高亮框是当前选中的那个。")
                hub.info("校准模式下本次没识别到的随从会沿用上一次结果（灰色显示），"
                         "方便反复右键识别、逐步对比升降变化。")
            else:
                save_calibration()
                state.clear_stale()
                overlay.render(state.slots)
                hub.info("退出校准模式，每个随从的偏移与大小已保存到 config.json。")
                for i in range(7):
                    info = slot_summary(cfg, i, overlay.screen_w, overlay.screen_h)
                    if info["dx_px"] or info["dy_px"] or info["scale"] != 1.0:
                        hub.info("  随从 %d：偏移 %+d, %+d px · 大小 %.2f 倍"
                                 % (i + 1, info["dx_px"], info["dy_px"], info["scale"]))
        elif kind == "select_slot":
            if overlay.calibrating:
                overlay.select_slot(payload)
                hub.info("已选中 %s，可用方向键微调、滚轮缩放。" % slot_label(payload))
            else:
                calibration_hint_once()
        elif kind == "nudge":
            dx, dy, step = payload
            if overlay.calibrating:
                nudge_slot(cfg, overlay.selected_slot, dx * step, dy * step,
                           overlay.screen_w, overlay.screen_h)
                sync_calibration()
            else:
                calibration_hint_once()
        elif kind == "scroll":
            if overlay.calibrating:
                scale_slot(cfg, overlay.selected_slot,
                           float(getattr(cfg, "roi_scale_step", 0.02)) * payload)
                sync_calibration()

    def pump() -> None:
        try:
            while True:
                kind, payload = events.get_nowait()
                handle(kind, payload)
        except queue.Empty:
            pass
        # 校准改动延迟落盘：连按方向键 / 滚轮时不必每一下都写文件
        if dirty["pending"] and time.time() - dirty["since"] > 0.6:
            save_calibration()
        render_hud()
        overlay.root.after(30, pump)

    # ---------------- 全局鼠标监听 ----------------
    try:
        from pynput import mouse as _mouse
        button_obj = getattr(_mouse.Button, cfg.trigger_button, _mouse.Button.right)

        def _btn_name(b) -> str:
            for name in ("left", "right", "middle"):
                if b == getattr(_mouse.Button, name):
                    return name
            return str(b)

        def on_click(x, y, *args):
            # 回调在监听线程：只做线程安全的状态更新与入队，绝不操作界面。
            #
            # 关键：pynput 对回调是【按位置】传参的，规范顺序为
            #     on_click(x, y, button, pressed[, injected])
            # 形参名不参与匹配！若把 button / pressed 写反，button 会拿到布尔值，
            # `button == button_obj` 恒为 False，表现为"能收到鼠标事件但不触发识别"。
            # 因此这里统一交给 parse_click_args 做规范化 + 类型判别兜底。
            #
            # 回调绝不能让任何异常逃逸：异常一旦冒泡到 pynput 的监听线程，会打印
            # "Unhandled exception in listener callback"，且本次点击在抛错处中断——
            # 表现就是"诊断能看到右键按下、却永远不触发识别"。因此整个回调体再裹
            # 一层兜底，任何意外都只记录、不上抛，保证监听始终存活、右键始终可用。
            hub.bump("mouse_event_count")
            try:
                _, _, button, pressed = parse_click_args(x, y, *args)
                name = _btn_name(button)
                if cfg.debug:
                    enqueue("mouse_any", (name, x, y, pressed))
                if pressed and button == button_obj:
                    enqueue("trigger", (name, x, y))
            except ValueError as exc:
                hub.warning("鼠标事件参数异常：%r" % (exc,))
            except Exception as exc:  # noqa: BLE001  回调内兜底：任何异常都不得逃逸到监听线程
                hub.bump("callback_error_count")
                hub.error("处理鼠标事件时出错（已忽略，不影响后续点击）：%r" % (exc,))

        def on_scroll(x, y, dx, dy):
            # 只在校准模式下把滚轮用于缩放识别区；其余时候完全不接管，
            # 不影响游戏 / 浏览器里的正常滚轮操作。
            if not overlay.calibrating:
                return
            try:
                if dy:
                    # pynput 的约定：dy > 0 表示向上滚
                    enqueue("scroll", 1 if dy > 0 else -1)
            except Exception as exc:  # noqa: BLE001  回调内兜底，异常不得逃逸
                hub.bump("callback_error_count")
                hub.error("处理滚轮事件时出错（已忽略）：%r" % (exc,))

        mouse_listener = _mouse.Listener(on_click=on_click, on_scroll=on_scroll)
        mouse_listener.daemon = True
        mouse_listener.start()
        time.sleep(0.25)  # 给监听线程一点启动时间，再判断是否存活
        if mouse_listener.is_alive():
            hub.set_status(listener_ok=True, listener_error="")
            hub.info("全局鼠标监听已启动：按下 鼠标%s 即触发识别。" % button)
        else:
            hub.set_status(listener_ok=False, listener_error="监听线程未存活")
            hub.warning("全局鼠标监听未启动成功（监听线程未存活）。请尝试以管理员身份运行。")
    except Exception as exc:  # noqa: BLE001
        hub.set_status(listener_ok=False, listener_error=str(exc))
        hub.error("全局鼠标监听启动失败：%r" % (exc,))
        hub.warning("可尝试以管理员身份运行；并检查安全软件是否拦截了全局键鼠钩子。")

    # ---------------- 全局键盘热键 ----------------
    # 这里用普通 Listener + 自实现的按键路由（keys.py），而不是 pynput 的
    # GlobalHotKeys：校准模式需要"按住方向键连续微调"（依赖系统自动重复），
    # GlobalHotKeys 只认"一次性激活"，表达不了连发；而且自实现的路由不依赖
    # pynput 就能单测（见 tests/test_keys.py）。
    try:
        from pynput import keyboard as _keyboard

        router = HotkeyRouter(cfg)

        def on_key_press(key):
            try:
                act = router.press(key_name(key))
            except Exception as exc:  # noqa: BLE001  回调内兜底，异常不得逃逸
                hub.bump("callback_error_count")
                hub.error("处理键盘按下事件时出错（已忽略）：%r" % (exc,))
                return
            if act is None:
                return
            action, arg = act
            if action == "nudge":
                enqueue("nudge", arg)
            elif action == "select":
                enqueue("select_slot", arg)
            else:
                enqueue(action)

        def on_key_release(key):
            try:
                router.release(key_name(key))
            except Exception as exc:  # noqa: BLE001
                hub.bump("callback_error_count")
                hub.error("处理键盘抬起事件时出错（已忽略）：%r" % (exc,))

        kb_listener = _keyboard.Listener(on_press=on_key_press, on_release=on_key_release)
        kb_listener.daemon = True
        kb_listener.start()
        time.sleep(0.25)  # 给监听线程一点启动时间，再判断是否存活
        if kb_listener.is_alive():
            hub.info("键盘热键已启用：清空 %s / 识别框 %s / 校准 %s / 退出 %s"
                     % (_key_label(cfg.reset_hotkey),
                        _key_label(getattr(cfg, "roi_hotkey", "<ctrl>+<shift>+b")),
                        _key_label(getattr(cfg, "calibrate_hotkey", "<f5>")),
                        _key_label(cfg.quit_hotkey)))
            hub.info("校准操作（需先按 %s 进入校准模式）：数字键 1-7 选随从（0=全部）"
                     " · 方向键微调 · 滚轮缩放大小。"
                     % _key_label(getattr(cfg, "calibrate_hotkey", "<f5>")))
        else:
            hub.warning("键盘监听线程未存活：热键与校准操作可能不可用。")
    except Exception as exc:  # noqa: BLE001
        hub.warning("键盘热键启动失败：%r（不影响鼠标触发）" % (exc,))

    # ---------------- 启动 ----------------
    hub.info("就绪：在炉石对局中按下 鼠标%s 识别对手随从高度。" % button)
    hub.info("识别位置不准时：按 %s 进入校准模式，逐个随从用方向键对齐识别框。"
             % _key_label(getattr(cfg, "calibrate_hotkey", "<f5>")))
    if not cfg.debug:
        hub.info("提示：如需排查，可用 --diagnose 参数启动，或把 config.json 的 debug 改为 true。")

    render_hud(force=True)
    overlay.root.after(30, pump)
    overlay.mainloop()


if __name__ == "__main__":
    main()
