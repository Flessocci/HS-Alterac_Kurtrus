"""统一反馈与日志中心：控制台 + 日志文件 + 运行状态（供覆盖层 HUD 读取）。

为什么需要它
------------
全局鼠标监听如果被安全软件或系统权限拦截，程序会"看起来毫无反应"——
界面没有变化，控制台也没有报错。本模块提供三条互补的反馈渠道：

1. 控制台：源码运行或控制台版 exe 直接可见（无控制台时自动跳过，不再抛异常）；
2. 日志文件：``logs/hearth-height-overlay-YYYYMMDD.log``，可事后排查；
3. 运行状态快照：线程安全，覆盖层用它绘制屏幕角落的常驻状态条（HUD）。

其它模块统一通过本模块（或其背后的 logger）输出信息，
避免各处 ``print`` 在无控制台打包后丢失。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Any, Dict

# 所有模块共用的 logger 名；直接 ``logging.getLogger("hearth_height_overlay")``
# 也能拿到同一个 logger，便于单独测试某个模块时不必引入本模块。
LOGGER_NAME = "hearth_height_overlay"

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
_TIME_FORMAT = "%H:%M:%S"
_MAX_BYTES = 2 * 1024 * 1024
_BACKUP_COUNT = 3


class FeedbackHub:
    """日志输出 + 运行状态快照的集中出口（单进程内线程安全）。"""

    def __init__(self) -> None:
        self.log = logging.getLogger(LOGGER_NAME)
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        self._configured = False
        self._lock = threading.Lock()
        # 供 HUD 渲染的字段，改动一律通过 set_status / bump（带锁）
        self._status: Dict[str, Any] = {
            "phase": "starting",          # starting / ready / scanning / ok / error
            "trigger_count": 0,           # 有效触发次数
            "mouse_event_count": 0,       # 收到的鼠标按下事件总数（含未触发识别的键）
            "callback_error_count": 0,    # 鼠标回调内部被兜底捕获的异常次数（正常应始终为 0）
            "listener_ok": None,          # None=启动中，True=正常，False=失败
            "listener_error": "",         # 监听失败原因
            "scanning": False,            # 是否正在识别
            "last_time": "",              # 最近一次识别完成时刻 HH:MM:SS
            "last_slots": 0,              # 最近一次识别到的随从数
            "last_elapsed_ms": 0,         # 最近一次识别耗时
            "last_summary": "",           # 最近一次识别摘要
            "last_error": "",             # 最近一次错误
            "last_mouse": "",             # 最近一个鼠标事件（诊断用）
            "diagnose": False,            # 是否诊断模式
            "log_path": "",               # 日志文件路径
        }

    # ---------------- 日志 ----------------
    def setup_logging(self, log_dir: str, console: bool = True, debug: bool = False) -> str:
        """初始化日志通道，返回日志文件路径（不可写时返回空串）。"""
        if self._configured:
            return self._status["log_path"]

        fmt = logging.Formatter(_LOG_FORMAT, _TIME_FORMAT)
        path = ""
        try:
            os.makedirs(log_dir, exist_ok=True)
            name = "hearth-height-overlay-%s.log" % datetime.now().strftime("%Y%m%d")
            path = os.path.join(log_dir, name)
            fh = RotatingFileHandler(
                path, maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            self.log.addHandler(fh)
        except Exception as exc:  # noqa: BLE001
            path = ""
            print("[警告] 日志文件不可写：%r，仅使用控制台输出。" % (exc,))

        # 无控制台的打包方式下 sys.stdout 可能是 None，此时跳过，避免抛异常
        if console and sys.stdout is not None:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            self.log.addHandler(sh)

        self.log.setLevel(logging.DEBUG if debug else logging.INFO)
        self._configured = True
        self._status["log_path"] = path
        return path

    def info(self, msg: str) -> None:
        self.log.info(msg)

    def debug(self, msg: str) -> None:
        self.log.debug(msg)

    def warning(self, msg: str) -> None:
        self.log.warning(msg)

    def error(self, msg: str) -> None:
        self.log.error(msg)

    def exception(self, msg: str) -> None:
        self.log.exception(msg)

    # ---------------- 运行状态 ----------------
    def set_status(self, **kw: Any) -> None:
        with self._lock:
            self._status.update(kw)

    def bump(self, key: str, delta: int = 1) -> int:
        """原子自增一个整数状态项并返回新值（多线程计数器用）。"""
        with self._lock:
            value = int(self._status.get(key, 0)) + delta
            self._status[key] = value
            return value

    def snapshot(self) -> Dict[str, Any]:
        """返回当前状态副本，可安全地跨线程读取。"""
        with self._lock:
            return dict(self._status)


# 进程内单例
hub = FeedbackHub()
