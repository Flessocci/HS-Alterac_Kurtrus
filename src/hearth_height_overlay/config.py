"""配置管理：读写 config.json，所有可调参数集中在此。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field

# 对手随从槽位数量（与 recognizer._SLOT_COUNT 保持一致）
SLOT_COUNT = 7

# 识别区缩放的可调范围（滚轮放大 / 缩小不会超出此区间）
ROI_SCALE_MIN = 0.5
ROI_SCALE_MAX = 3.0


def _slot_list(value, default: float, minimum=None, maximum=None,
               length: int = SLOT_COUNT) -> list:
    """把配置里的「每槽独立值」规整成长度固定的浮点列表。

    兼容三种情况，避免识别几何拿到非法值后整屏错位：
    - 旧 config.json 里没有这个字段（传 None -> 全默认值）；
    - 用户手改坏了（长度不对、写了字符串）；
    - 数值越界（缩放会被夹到 ROI_SCALE_MIN..ROI_SCALE_MAX）。
    """
    try:
        seq = list(value)
    except TypeError:
        seq = []
    out = []
    for i in range(length):
        try:
            item = float(seq[i])
        except (IndexError, TypeError, ValueError):
            item = float(default)
        if minimum is not None:
            item = max(minimum, item)
        if maximum is not None:
            item = min(maximum, item)
        out.append(item)
    return out


@dataclass
class AppConfig:
    # 警戒高度：当前高度低于该值时，高度数字显示为红色
    warn_height: int = 10

    # 触发热键（pynput 形式的鼠标按钮名）：右键
    trigger_button: str = "right"

    # 清屏 / 重置历史热键（键盘组合，例如 "<ctrl>+<shift>+r"）
    reset_hotkey: str = "<ctrl>+<shift>+r"
    # 退出程序热键：ESC（单键，按住不放只触发一次）
    quit_hotkey: str = "<esc>"
    # 显示/隐藏 7 个血量识别框（不进入校准模式）
    roi_hotkey: str = "<ctrl>+<shift>+b"
    # 进入/退出校准模式（默认 F5）：显示识别框，用数字键 / 方向键 / 滚轮
    # 逐个随从微调识别位置与大小（详见 README「校准模式」一节）
    calibrate_hotkey: str = "<f5>"

    # 显示颜色（覆盖层用的 6 位 hex，不含 alpha）
    color_safe: str = "#3B82F6"      # 安全高度：蓝色
    color_warn: str = "#EF4444"      # 低于警戒：红色
    color_drop: str = "#FACC15"      # 高度下降（↓N）：黄色
    color_rise: str = "#22C55E"      # 高度上升（↑N）：绿色
    color_flat: str = "#E5E7EB"      # 高度不变（~~）：浅灰白
    color_hp: str = "#F97316"        # 识别出的生命值（显示在血量上方，便于核对）：橙色
    color_stale: str = "#9CA3AF"     # 校准模式下沿用上一次结果的槽位（灰色）
    color_basis: str = "#A78BFA"     # 校准基准（进入校准模式时回退出来的上一轮结果）：淡紫

    # 高度变化提示：下降 ↓N、上升 ↑N、不变用下面的符号
    flat_symbol: str = "~~"

    # 字体
    font_family: str = "Microsoft YaHei UI"
    font_size: int = 26           # 1080p 下的像素字号，按分辨率等比缩放

    # 识别结果置信度低于该值时不在覆盖层显示（0~1）
    min_confidence: float = 0.55

    # ---- 数字配色（同色连通区识别） ----
    # 谜题画面里生命值数字通常是绿色或白色；普通对局里受伤随从的数字会变红。
    # 三种颜色各自生成一张掩码、各自求连通区——只有同色才相连，于是血条上的
    # 红色箭头不会与绿色数字焊成一块（这正是两位数个位 1↔7、5↔3、0↔6 抖动的根源）。
    color_green: bool = True
    color_white: bool = True
    color_red: bool = False
    # 连通区面积下限（像素个数，不是识别区大小）：数字块实测 139~259 像素，
    # 抓屏噪点 <= 20 像素，取 60 可挡掉噪点而不误伤数字。
    component_min_area: int = 60
    # 单个连通区宽度上限（相对单个数字格宽的比例）：超过则视为两字粘连或多余墨迹，丢弃
    max_glyph_width_ratio: float = 0.95

    # ---- 反馈与日志 ----
    # 屏幕角落常驻状态条（HUD）：显示监听状态、触发次数、最近识别结果与耗时
    hud_enabled: bool = True
    # HUD 位置：top-left / top-right / bottom-left / bottom-right
    hud_corner: str = "top-left"
    # HUD 字号（1080p 像素，按分辨率等比缩放）
    hud_font_size: int = 16
    # HUD 与屏幕边缘的间距（1080p 像素，按分辨率缩放）
    hud_margin: int = 16
    # 打印调试信息；也可用命令行 --diagnose 临时开启（记录每个鼠标事件）
    debug: bool = False

    # ---- 标注位置（两行字：第一行当前高度，第二行高度变化） ----
    # 显示在随从的哪一侧：left（默认，随从左侧）/ right
    label_side: str = "left"
    # 标注与随从血量数字中心的水平间距（1080p 像素，按分辨率缩放）
    label_gap: int = 42
    # 在以上基准位置之上的额外偏移（1080p 像素，按分辨率等比缩放；正值=右/下，负值=左/上）
    # 用于微调标注整体位置：横向偏移按屏幕宽度缩放，纵向偏移按屏幕高度缩放
    overlay_offset_x: int = 22
    overlay_offset_y: int = -110
    # 两行文字之间的行距（1080p 像素，按分辨率缩放；0 = 按字号自动，约 1.35 倍字号）
    label_line_spacing: int = 50

    # ---- 识别值核对（显示在随从血量数字正上方，用于发现 52 误识别成 62 这类错误） ----
    # 是否显示识别出的生命值；建议在排查识别错误时开启，确认无误后可关闭
    show_recognized_hp: bool = True
    # 识别值相对血量数字中心的纵向偏移（1080p 像素，按屏幕高度缩放；负值=更靠上）
    hp_overlay_offset_y: int = -46
    # 识别值字号（1080p 像素，按分辨率缩放）
    hp_font_size: int = 22

    # ---- 识别区可视化与校准 ----
    # 启动时是否显示 7 个血量识别框（也可用 roi_hotkey 随时切换）
    show_roi: bool = False
    # 识别框颜色（仅查看时）
    color_roi: str = "#22D3EE"
    # 校准模式下识别框颜色
    color_roi_calibrate: str = "#F97316"
    # 校准模式下「当前选中的那个识别框」的颜色（其余框仍用上面的颜色）
    color_roi_selected: str = "#FFFFFF"
    # 识别区整体校准偏移（相对画面宽/高的比例；校准模式自动保存，也可手工填，
    # 例如整体右偏 8px@1920 ≈ 0.00417）。默认 0 即出厂几何。
    roi_offset_x: float = 0.0
    roi_offset_y: float = 0.0

    # ---- 每个随从识别区的独立校准（7 个槽位各一份，叠加在整体偏移之上） ----
    # 各机器上随从槽位与画面边框的偏差不一样、越靠右往往偏得越多：只调整体偏移会
    # 出现"第 1 个对准了、第 7 个还差两三像素"，而识别框只差 1 个像素压在数字笔画
    # 边缘时，同一个数字就会在 1/7、5/3、0/6 之间反复横跳。校准模式（F5）下用数字键
    # 选中随从、方向键逐像素平移、滚轮缩放大小，这三个列表由程序自动写入，也可手工填。
    # 长度固定 7，单位是相对画面宽/高的比例（跨分辨率等比生效）。
    roi_slot_offset_x: list = field(default_factory=lambda: [0.0] * SLOT_COUNT)
    roi_slot_offset_y: list = field(default_factory=lambda: [0.0] * SLOT_COUNT)
    # 每个随从识别区的大小倍率（1.0 = 出厂大小）
    roi_slot_scale: list = field(default_factory=lambda: [1.0] * SLOT_COUNT)
    # 方向键每按一次的平移像素数（屏幕像素）；按住 Shift 时用下面的加速值
    roi_step_px: int = 1
    roi_step_fast_px: int = 5
    # 滚轮滚一格的缩放幅度（倍率增量）
    roi_scale_step: float = 0.02

    # 资源文件名（位于 assets/ 下）
    table_file: str = "height_table.txt"
    builtin_template_file: str = "builtin_templates.npz"
    learned_template_file: str = "learned_templates.npz"

    def __post_init__(self) -> None:
        """规整「每槽独立校准」三个列表：补齐长度、非法值回落、越界夹紧。"""
        self.roi_slot_offset_x = _slot_list(self.roi_slot_offset_x, 0.0)
        self.roi_slot_offset_y = _slot_list(self.roi_slot_offset_y, 0.0)
        self.roi_slot_scale = _slot_list(
            self.roi_slot_scale, 1.0, ROI_SCALE_MIN, ROI_SCALE_MAX)

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str) -> "AppConfig":
        if not os.path.exists(path):
            cfg = cls()
            cfg.save(path)
            return cfg
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        # 热键默认值迁移（只升级"还是旧默认值"的项，用户自己改过的原样保留）：
        # - v1.4.0 起校准热键由 Ctrl+Shift+C 改为 F5；
        # - v1.4.2 起退出热键由 Ctrl+Shift+Q 改为 ESC。
        if known.get("calibrate_hotkey") == "<ctrl>+<shift>+c":
            known["calibrate_hotkey"] = cls.__dataclass_fields__["calibrate_hotkey"].default
        if known.get("quit_hotkey") == "<ctrl>+<shift>+q":
            known["quit_hotkey"] = cls.__dataclass_fields__["quit_hotkey"].default
        return cls(**known)


def resource_path(filename: str) -> str:
    """兼容 PyInstaller 单文件模式的资源路径解析。"""
    base = getattr(__import__("sys"), "_MEIPASS", None)
    if base:
        candidate = os.path.join(base, "assets", filename)
        if os.path.exists(candidate):
            return candidate
    here = os.path.dirname(os.path.abspath(__file__))
    # 源码布局：项目根/assets，包在 根/src/包名
    root = os.path.abspath(os.path.join(here, "..", ".."))
    return os.path.join(root, "assets", filename)
