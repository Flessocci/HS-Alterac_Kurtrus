"""每个随从识别区独立校准的回归测试（纯逻辑 + 识别几何，不依赖界面）。

运行：
    cd 项目根目录
    python tests/test_calibration.py

覆盖：
1. config 里"每槽独立校准"三个列表的长度/非法值兜底；
2. 校准运算（方向键平移按屏幕像素 -> 比例、滚轮缩放及上下限、整体 vs 单槽）；
3. 识别几何（slot_center / slot_digit_band / slot_roi_rects）确实按每槽参数变化，
   且默认参数下与出厂几何逐像素一致（保证既有识别回归不受影响）；
4. 状态层在校准模式下的两种历史保留：进入时回退一轮（基准）、本轮没识别到时沿用上次结果。
"""
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay import recognizer as rc
from hearth_height_overlay.calibration import (
    SCALE_MAX,
    SCALE_MIN,
    SLOT_COUNT,
    nudge_slot,
    scale_slot,
    slot_summary,
)
from hearth_height_overlay.config import AppConfig
from hearth_height_overlay.height_table import HeightTable
from hearth_height_overlay.layout import label_lines
from hearth_height_overlay.state import HeightState, SlotState

W, H = 1920, 1009
TABLE = HeightTable.load(os.path.join(ROOT, "assets", "height_table.txt"))
# 取真实数据表里高度最大 / 最小 / 居中的生命值，用于构造"下降 / 上升"场景
_HIGH_HP, _HIGH_H = max(TABLE.hp_to_height.items(), key=lambda kv: kv[1])
_LOW_HP, _LOW_H = min(TABLE.hp_to_height.items(), key=lambda kv: kv[1])
_HEIGHTS = sorted(set(TABLE.hp_to_height.values()))
_MID_H = _HEIGHTS[len(_HEIGHTS) // 2]
_MID_HP = next(hp for hp, height in TABLE.hp_to_height.items() if height == _MID_H)


def _apply(cfg):
    """把 config 的校准同步给识别几何（与 main.sync_calibration 同一套调用）。"""
    rc.set_calibration(cfg.roi_offset_x, cfg.roi_offset_y,
                       cfg.roi_slot_offset_x, cfg.roi_slot_offset_y,
                       cfg.roi_slot_scale)


def test_config_slot_lists_normalized():
    cfg = AppConfig(roi_slot_offset_x=[0.001], roi_slot_scale=["bad", 2.0, 0.1])
    assert len(cfg.roi_slot_offset_x) == SLOT_COUNT, "横向偏移应补齐到 7 项"
    assert len(cfg.roi_slot_offset_y) == SLOT_COUNT
    assert len(cfg.roi_slot_scale) == SLOT_COUNT
    assert cfg.roi_slot_offset_x[0] == 0.001, "合法值应保留"
    assert cfg.roi_slot_offset_x[6] == 0.0, "缺失项应回落默认 0"
    assert cfg.roi_slot_scale[0] == 1.0, "非法值应回落默认 1.0"
    assert cfg.roi_slot_scale[1] == 2.0
    assert cfg.roi_slot_scale[2] == SCALE_MIN, "超出下限应被夹到最小值"
    print("每槽校准列表长度/非法值兜底 [OK]")


def test_config_migrates_old_calibrate_hotkey():
    """旧配置里校准热键还是 Ctrl+Shift+C 时自动升级为 F5；用户改过的则保留。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"calibrate_hotkey": "<ctrl>+<shift>+c"}, f)
        cfg = AppConfig.load(path)
        assert cfg.calibrate_hotkey == "<f5>", "旧默认校准热键应升级为 F5"

        with open(path, "w", encoding="utf-8") as f:
            json.dump({"calibrate_hotkey": "<ctrl>+<alt>+z"}, f)
        cfg2 = AppConfig.load(path)
        assert cfg2.calibrate_hotkey == "<ctrl>+<alt>+z", "用户自定义热键应保留"
    print("旧配置校准热键迁移 [OK]")


def test_config_migrates_old_quit_hotkey():
    """旧配置里退出热键还是 Ctrl+Shift+Q 时自动升级为 ESC；用户改过的则保留。"""
    assert AppConfig().quit_hotkey == "<esc>", "退出热键默认应为 ESC"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"quit_hotkey": "<ctrl>+<shift>+q"}, f)
        cfg = AppConfig.load(path)
        assert cfg.quit_hotkey == "<esc>", "旧默认退出热键应升级为 ESC"

        with open(path, "w", encoding="utf-8") as f:
            json.dump({"quit_hotkey": "<ctrl>+<alt>+x"}, f)
        cfg2 = AppConfig.load(path)
        assert cfg2.quit_hotkey == "<ctrl>+<alt>+x", "用户自定义退出热键应保留"
    print("旧配置退出热键迁移 [OK]")


def test_nudge_converts_pixels_to_ratio():
    cfg = AppConfig()
    nudge_slot(cfg, 2, 6, -3, W, H)
    assert abs(cfg.roi_slot_offset_x[2] - 6.0 / W) < 1e-12
    assert abs(cfg.roi_slot_offset_y[2] - (-3.0) / H) < 1e-12
    assert cfg.roi_slot_offset_x[1] == 0.0, "只应改动选中的那个随从"
    assert cfg.roi_slot_offset_y[6] == 0.0
    nudge_slot(cfg, -1, 10, 0, W, H)
    assert abs(cfg.roi_offset_x - 10.0 / W) < 1e-12, "slot<0 改整体偏移"
    assert cfg.roi_slot_offset_x[2] == 6.0 / W, "整体平移不应覆盖单槽偏移"
    print("方向键平移（屏幕像素 -> 比例）[OK]")


def test_nudge_reports_pixels_back():
    cfg = AppConfig()
    for _ in range(4):
        nudge_slot(cfg, 0, -1, 1, W, H)
    info = slot_summary(cfg, 0, W, H)
    assert info["dx_px"] == -4, "按 4 次左键应显示 -4 px，实际 %r" % info["dx_px"]
    assert info["dy_px"] == 4
    all_info = slot_summary(cfg, -1, W, H)
    assert all_info["dx_px"] == 0 and all_info["scale"] == 1.0
    print("提示条回读像素值 [OK]")


def test_scale_clamped_and_independent():
    cfg = AppConfig()
    scale_slot(cfg, 3, 0.2)
    assert abs(cfg.roi_slot_scale[3] - 1.2) < 1e-9
    assert cfg.roi_slot_scale[2] == 1.0, "缩放应只影响选中的随从"
    for _ in range(200):
        scale_slot(cfg, 3, 0.02)
    assert cfg.roi_slot_scale[3] == SCALE_MAX, "放大应被夹在上限"
    for _ in range(400):
        scale_slot(cfg, 3, -0.02)
    assert cfg.roi_slot_scale[3] == SCALE_MIN, "缩小应被夹在下限"

    cfg2 = AppConfig()
    scale_slot(cfg2, -1, 0.1)
    assert all(abs(s - 1.1) < 1e-9 for s in cfg2.roi_slot_scale), "全部缩放应同时生效"
    print("滚轮缩放与上下限 [OK]")


def test_geometry_unchanged_at_defaults():
    """默认校准下识别几何必须与出厂常量逐像素一致（保住既有识别回归）。"""
    rc.set_calibration(0.0, 0.0)
    cx, cy = rc.slot_center(3, W, H)
    assert abs(cx - (0.3156 + 3 * 0.06807) * W) < 1e-9
    assert abs(cy - (0.3974 + 0.0337 / 2.0) * H) < 1e-9
    y0, y1 = rc.slot_digit_band(W, H, 3)
    assert y0 == int((0.3974 - 0.003) * H), "出厂带高应与历史算式一致"
    assert y1 == int((0.3974 + 0.0337 + 0.005) * H)
    assert abs(rc.slot_digit_width(3, W) - 0.0185 * W) < 1e-9
    print("默认校准下几何与出厂一致 [OK]")


def test_per_slot_offset_moves_only_that_slot():
    cfg = AppConfig()
    _apply(cfg)
    rect_before = rc.slot_roi_rects(W, H, 2)[2]["window"]
    center_before = rc.slot_center(2, W, H)
    other_before = rc.slot_center(1, W, H)
    nudge_slot(cfg, 2, 6, -4, W, H)
    _apply(cfg)
    center_after = rc.slot_center(2, W, H)
    assert abs(center_after[0] - center_before[0] - 6.0) < 1e-6, "横向应右移 6px"
    assert abs(center_after[1] - center_before[1] + 4.0) < 1e-6, "纵向应上移 4px"
    assert abs(rc.slot_center(1, W, H)[0] - other_before[0]) < 1e-9, "其它随从不应移动"
    rect_after = rc.slot_roi_rects(W, H, 2)[2]["window"]
    # 识别框与切分共用同一套几何：框也要跟着走（int 截断允许 1px 误差）
    assert abs((rect_after[0] - rect_before[0]) - 6) <= 1, "识别框应随偏移平移"
    assert abs((rect_after[1] - rect_before[1]) + 4) <= 1, "识别框应随偏移上移"
    rc.set_calibration(0.0, 0.0)
    print("单槽偏移只影响该随从 [OK]")


def test_per_slot_scale_widens_and_tallens():
    cfg = AppConfig()
    scale_slot(cfg, 4, 0.25)
    _apply(cfg)
    assert abs(rc.slot_digit_width(4, W) - 0.0185 * W * 1.25) < 1e-9
    assert abs(rc.slot_digit_width(3, W) - 0.0185 * W) < 1e-9, "其它随从大小不变"
    band_small = rc.slot_digit_band(W, H, 3)
    band_big = rc.slot_digit_band(W, H, 4)
    assert (band_big[1] - band_big[0]) > (band_small[1] - band_small[0]), "放大后数字带应更高"
    # 放大只改变大小：中线（= 随从血量中心）不动
    cy_small = rc.slot_center(3, W, H)[1]
    cy_big = rc.slot_center(4, W, H)[1]
    center_band_big = (band_big[0] + band_big[1]) / 2.0
    assert abs(center_band_big - cy_big) < 2.0, "数字带仍应以血量中心为中心"
    assert cy_small == cy_big, "缩放不应改变随从中心"
    rc.set_calibration(0.0, 0.0)
    print("单槽缩放（宽度与带高）[OK]")


def test_rects_reflect_two_slots_independently():
    """两个随从各自独立偏移：互不干扰，且整体偏移仍对其叠加生效。"""
    cfg = AppConfig()
    nudge_slot(cfg, 0, -5, 0, W, H)
    nudge_slot(cfg, 6, 5, 2, W, H)
    nudge_slot(cfg, -1, 3, 0, W, H)
    _apply(cfg)
    c0 = rc.slot_center(0, W, H)[0]
    c6 = rc.slot_center(6, W, H)[0]
    expect0 = (0.3156 + 0 * 0.06807) * W + 3 - 5
    expect6 = (0.3156 + 6 * 0.06807) * W + 3 + 5
    assert abs(c0 - expect0) < 1e-6
    assert abs(c6 - expect6) < 1e-6
    rc.set_calibration(0.0, 0.0)
    print("多槽独立偏移 + 整体叠加 [OK]")


def test_calibration_keeps_previous_on_miss():
    """校准模式：本次没识别到的槽沿用上一次结果，反复识别时升降对比不断链。"""
    st = HeightState(TABLE)
    # 第一次识别 -> 首次（只显示高度）
    st.update({0: _HIGH_HP}, keep_previous_on_miss=True)
    assert st.slots[0].height == _HIGH_H and st.slots[0].is_first, "首次识别只显示高度"

    # 第二次识别 -> 建立升降基准
    st.update({0: _LOW_HP}, keep_previous_on_miss=True)
    assert st.slots[0].is_first is False and st.slots[0].delta == _LOW_H - _HIGH_H

    # 本次没识别到：沿用上一次，而不是复位成"首次"
    st.update({}, keep_previous_on_miss=True)
    assert st.slots[0].height == _LOW_H, "应沿用上一次结果"
    assert st.slots[0].stale is True, "应标记为沿用缓存"
    assert st.slots[0].is_first is False, "沿用后不能退回首次"

    # 调准识别区后再识别：升降对比立刻有效
    st.update({0: _HIGH_HP}, keep_previous_on_miss=True)
    assert st.slots[0].stale is False, "本次识别成功应清除沿用标记"
    assert st.slots[0].delta == _HIGH_H - _LOW_H, "应与上一次高度做差"
    assert label_lines(st.slots[0], AppConfig())[1][0] == "↑%d" % (_HIGH_H - _LOW_H)

    # 同一个画面连续两次都能读到 -> 显示"不变"
    st.update({0: _HIGH_HP}, keep_previous_on_miss=True)
    assert st.slots[0].delta == 0
    assert label_lines(st.slots[0], AppConfig())[1][0] == "~~"
    print("校准模式沿用上一次结果 [OK]")


def test_enter_calibration_rolls_back_one_round():
    """进入校准模式时回退到上一轮结果：新读数与"上一轮"做差，而非与刚这轮。"""
    assert _MID_H not in (_HIGH_H, _LOW_H), "数据表取值应保证中间高度不与极值重复"
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP})                 # 第一轮：a
    assert st.slots[0].height == _HIGH_H
    st.update({0: _LOW_HP})                  # 第二轮：b（可疑，正因如此才要校准）
    assert st.slots[0].height == _LOW_H and st.slots[0].last_height == _HIGH_H

    rolled = st.enter_calibration()
    assert rolled is True, "有上一轮结果时应回退"
    assert st.slots[0].height == _HIGH_H, "回退后基准应是上一轮的结果 a"
    assert st.slots[0].basis is True, "回退出来的槽应标记为校准基准"
    assert st.slots[0].is_first is True, "退到只有一轮时的状态：只显示高度"
    lines = label_lines(st.slots[0], AppConfig())
    assert lines[0] == (str(_HIGH_H), AppConfig().color_safe), "基准值仍按警戒色显示"
    assert lines[1][0] == "基准", "第二行应标出这是校准基准"

    # 校准中重新识别出 b'：应与上一轮 a 做差（而不是与 b）
    st.update({0: _MID_HP}, keep_previous_on_miss=True)
    assert st.slots[0].basis is False, "重新识别后基准标记应清除"
    assert st.slots[0].delta == _MID_H - _HIGH_H, "应与回退后的基准 a 做差"
    print("进入校准模式回退一轮 [OK]")


def test_enter_calibration_keeps_current_without_previous():
    """只识别过一轮（或尚未识别）时没有上一轮可退，保持当前结果不动。"""
    st = HeightState(TABLE)
    assert st.enter_calibration() is False, "尚未识别时不应回退"
    assert all(s.height is None for s in st.slots.values())

    st.update({0: _HIGH_HP})
    assert st.enter_calibration() is False, "只识别过一轮时不应回退"
    assert st.slots[0].height == _HIGH_H, "应保持当前结果"
    assert st.slots[0].basis is False, "没有回退就不应有基准标记"
    print("无上一轮结果时保持现状 [OK]")


def test_enter_calibration_rolls_back_only_once():
    """回退只发生一次：同一次进入再按不会继续往前退。"""
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP})
    st.update({0: _LOW_HP})
    st.enter_calibration()
    assert st.slots[0].height == _HIGH_H
    assert st.enter_calibration() is False, "同一份历史不应重复回退"
    assert st.slots[0].height == _HIGH_H, "重复进入应保持现状"
    print("回退只发生一次 [OK]")


def test_enter_calibration_skips_slots_without_result():
    """回退只针对上一轮读到过的槽：空槽仍为空，不冒出假高度。"""
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP, 1: _LOW_HP})
    st.update({0: _LOW_HP})                  # 第二轮只有随从 1 读到
    assert st.enter_calibration() is True
    assert st.slots[0].height == _HIGH_H, "随从 1 应回退到上一轮结果"
    assert st.slots[1].height == _LOW_H, "随从 2 上一轮也有结果，应一并回退"
    st2 = HeightState(TABLE)
    st2.update({2: _HIGH_HP})
    st2.update({2: _LOW_HP})
    st2.enter_calibration()
    assert st2.slots[0].height is None, "从未读到过的槽不应回退出高度"
    assert st2.slots[0].basis is False, "空槽不应标记基准"
    print("回退不制造空槽假高度 [OK]")


def test_default_update_still_resets_on_miss():
    """普通模式保持原行为：随从离场（没识别到）即清空该槽历史。"""
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP})
    st.update({})
    assert st.slots[0].height is None, "普通模式应复位空槽"
    assert st.slots[0].is_first is True
    assert st.slots[0].stale is False
    print("普通模式空槽复位行为保持 [OK]")


def test_label_lines_stale_gray_and_normal_colors():
    """沿用上次的槽用灰色两行；正常槽按警戒高度红/蓝 + 升降色。"""
    cfg = AppConfig()
    stale = SlotState(hp=_HIGH_HP, height=20, last_height=22, is_first=False, stale=True)
    lines = label_lines(stale, cfg)
    assert len(lines) == 2
    assert lines[0] == ("20", cfg.color_stale), "沿用槽高度应用灰色"
    assert lines[1] == ("未识别", cfg.color_stale), "沿用槽第二行应标明未识别"

    stale.stale = False
    lines = label_lines(stale, cfg)
    assert lines[0] == ("20", cfg.color_safe), "高于警戒应蓝色"
    assert lines[1] == ("↓2", cfg.color_drop), "下降应黄色 ↓N"

    warn = SlotState(height=cfg.warn_height - 1, last_height=20, is_first=False)
    assert label_lines(warn, cfg)[0][1] == cfg.color_warn, "低于警戒应红色"
    rise = SlotState(height=20, last_height=12, is_first=False)
    assert label_lines(rise, cfg)[1] == ("↑8", cfg.color_rise), "上升应绿色 ↑N"
    print("沿用槽灰色 / 正常槽红蓝与升降色 [OK]")


def test_label_lines_basis_marker():
    """校准基准：第一行仍按警戒高度上红 / 蓝，第二行用紫色写"基准"。"""
    cfg = AppConfig()
    basis = SlotState(height=25, is_first=True, basis=True)
    assert label_lines(basis, cfg) == [
        ("25", cfg.color_safe), ("基准", cfg.color_basis)], "基准值应蓝 + 紫色基准"

    low = SlotState(height=cfg.warn_height - 1, is_first=True, basis=True)
    assert label_lines(low, cfg) == [
        (str(cfg.warn_height - 1), cfg.color_warn), ("基准", cfg.color_basis)], \
        "低于警戒的基准值应显示红色"

    # 沿用缓存优先于基准标记（stale 的槽不显示基准）
    both = SlotState(height=25, is_first=False, stale=True, basis=True)
    assert label_lines(both, cfg)[1][0] == "未识别"
    print("校准基准标注 [OK]")


def test_clear_stale_resets_flag():
    """退出校准模式清掉沿用标记，但保留已缓存的高度。"""
    st = HeightState(TABLE)
    st.update({1: _HIGH_HP}, keep_previous_on_miss=True)
    st.update({}, keep_previous_on_miss=True)
    assert st.slots[1].stale is True
    st.clear_stale()
    assert all(not s.stale for s in st.slots.values()), "退出校准模式应清掉沿用标记"
    assert st.slots[1].height == _HIGH_H, "清标记不改变已缓存的高度"
    print("退出校准模式清理沿用标记 [OK]")


def test_clear_stale_also_clears_basis():
    """clear_stale 同时清掉"校准基准"标记（进入 / 退出校准模式都会调用）。"""
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP})
    st.update({0: _LOW_HP})
    st.enter_calibration()
    assert st.slots[0].basis is True
    st.clear_stale()
    assert st.slots[0].basis is False, "应清掉基准标记"
    assert st.slots[0].height == _HIGH_H, "清标记不改变高度"
    print("清理校准基准标记 [OK]")


def test_reset_clears_previous_snapshot():
    """重置历史后不应还能回退出上一轮结果。"""
    st = HeightState(TABLE)
    st.update({0: _HIGH_HP})
    st.update({0: _LOW_HP})
    st.reset()
    assert st.enter_calibration() is False, "重置后没有可回退的历史"
    assert all(s.height is None for s in st.slots.values())
    print("重置后不再回退 [OK]")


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
