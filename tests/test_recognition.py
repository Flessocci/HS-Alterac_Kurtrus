"""端到端测试：用真实截图验证识别、查表、状态变化、分辨率自适应与性能。

运行：
    cd 项目根目录
    python tests/test_recognition.py
"""
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay.height_table import HeightTable
from hearth_height_overlay.recognizer import DigitRecognizer, HpRecognizer
from hearth_height_overlay.state import HeightState

# 实战截图真值：sample1/2/3 为 1920x1009（无边框窗口），
# live_fullscreen 为 1920x1080（全屏实时帧，含随从边框串色、相邻数字渗墨等难例）
GT = {
    os.path.join(ROOT, "screenshots", "sample1.png"): [76, 21, 73, 15, 12, 83, 36],
    os.path.join(ROOT, "screenshots", "sample2.png"): [62, 14, 93, 60, 73, 46, 77],
    # 专项回归：曾把第 3 个随从的 52 误识别成 62（弱模板数字 5 样本不足）
    os.path.join(ROOT, "screenshots", "sample3.png"): [47, 87, 52, 65, 18, 37, 78],
    # 专项回归：切分杂墨曾把 32→82、5→3、50→52、59→30
    os.path.join(ROOT, "screenshots", "live_fullscreen.png"): [32, 5, 50, 74, 93, 60, 59],
    # 专项回归：槽位整体左偏 + 底部同色装饰横条把两位数字焊成一块，
    # 固定物理格曾把个位"4"劈进十位格（14→11）
    os.path.join(ROOT, "screenshots", "sample4.png"): [34, 26, 9, 22, 20, 67, 14],
    # 专项回归（同色连通区）：血条红箭头与绿色数字像素相邻，旧的"固定格切分"把
    # 红箭头算进同一连通区、压在两位数分缝上，曾把 19→10、15→13。新流程按同色
    # 分别求连通区，红箭头不进绿掩码。
    os.path.join(ROOT, "screenshots", "sample5.png"): [19, 61, 22, 22, 55, 15, 20],
}

# 性能红线：整屏 7 槽识别必须在 120ms 内（向量化匹配；防止模板增多后退回秒级）
MAX_RECOGNIZE_MS = 120.0


def main():
    table = HeightTable.load(os.path.join(ROOT, "assets", "height_table.txt"))
    print("高度表：" + table.summary())
    assert len(table.valid_hp) == 99, f"期望99个合法生命值，实际{len(table.valid_hp)}"

    dr = DigitRecognizer.load(os.path.join(ROOT, "assets", "builtin_templates.npz"))
    assert dr.digit_count() == 10, f"模板应覆盖0-9，实际{dr.digit_count()}个"
    rec = HpRecognizer(dr, valid_hp=table.valid_hp)

    state = HeightState(table)
    all_ok = True
    for path, truth in GT.items():
        bgr = cv2.imread(path)
        t0 = time.perf_counter()
        readings = rec.read_screen(bgr)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        hp_map = {r.slot: r.hp for r in readings}
        slots = state.update(hp_map)
        print(f"\n=== {os.path.basename(path)} （识别耗时 {elapsed_ms:.1f} ms）===")
        for i in range(7):
            hp = hp_map.get(i)
            height = slots[i].height
            ok = hp == truth[i]
            all_ok &= ok
            conf = readings[i].confidence
            print(f"槽{i+1}: 识别HP={hp:<3} 真实={truth[i]:<3} 高度={height:<3} "
                  f"置信度={conf:.2f} {'OK' if ok else 'XXX 错误'}")

    # 52 专项：sample3 第 3 槽必须识别为 52（高度18），而不是 62（高度21）
    bgr3 = cv2.imread(os.path.join(ROOT, "screenshots", "sample3.png"))
    r3 = rec.read_screen(bgr3)
    assert r3[2].hp == 52, f"槽3应为52，实际{r3[2].hp}"
    assert table.get_height(52) == 18 and table.get_height(62) == 21

    # 同色连通区专项：sample5 第 1 槽必须 19（不是 10）、第 6 槽必须 15（不是 13）
    bgr5 = cv2.imread(os.path.join(ROOT, "screenshots", "sample5.png"))
    r5 = rec.read_screen(bgr5)
    assert r5[0].hp == 19, f"槽1应为19，实际{r5[0].hp}"
    assert r5[5].hp == 15, f"槽6应为15，实际{r5[5].hp}"

    # 性能：连续多次取平均，避免首帧加载抖动
    rec.read_screen(bgr3)
    timings = []
    for _ in range(10):
        t0 = time.perf_counter()
        rec.read_screen(bgr3)
        timings.append((time.perf_counter() - t0) * 1000.0)
    avg_ms = sum(timings) / len(timings)
    print(f"\n整屏识别平均耗时 {avg_ms:.1f} ms（红线 {MAX_RECOGNIZE_MS:.0f} ms）")
    assert avg_ms <= MAX_RECOGNIZE_MS, f"识别过慢：{avg_ms:.1f}ms > {MAX_RECOGNIZE_MS}ms"

    # 分辨率自适应提示（不作为硬性门槛）：标准实战分辨率（1920 宽）必须全对；
    # 缩放到其它窗口宽度时，重采样会改变像素字体边缘，极少数形似数字可能误判，
    # 此时可用 tools/learn_templates.py 学习自己分辨率的模板（见 README）。
    h0, w0 = bgr3.shape[:2]
    truth3 = GT[os.path.join(ROOT, "screenshots", "sample3.png")]
    for target_w, interp in ((1600, cv2.INTER_LINEAR), (2200, cv2.INTER_CUBIC)):
        rs = cv2.resize(bgr3, (target_w, int(round(h0 * target_w / w0))),
                        interpolation=interp)
        hp_rs = [r.hp for r in rec.read_screen(rs)]
        miss = [i + 1 for i in range(7) if hp_rs[i] != truth3[i]]
        if miss:
            print(f"[提示] 缩放到{target_w}宽时槽位{miss}与标准分辨率不一致，"
                  f"可学习该分辨率模板；不影响标准分辨率结果")
        else:
            print(f"分辨率自适应（{target_w} 宽）识别正确")

    # 单独验证高度查表与多对一
    assert table.get_height(76) == 23
    assert table.get_height(68) == 23  # 76 与 68 同为高度23（多对一）
    assert table.get_height(62) == 21

    # 切分杂墨剔除：合成"数字主体 + 贴边细竖线"，必须只保留主连通域
    from hearth_height_overlay.recognizer import _isolate_main_component
    cell = np.zeros((40, 30), np.uint8)
    cell[5:35, 8:22] = 255          # 数字主体
    cell[0:35, 0:1] = 255           # 贴边细竖线（相邻数字边缘 / 随从边框渗入）
    iso = _isolate_main_component(cell)
    ys, xs = np.where(iso > 0)
    assert xs.min() >= 7, f"贴边细竖线未被剔除：xs.min()={xs.min()}"
    print("切分杂墨剔除（贴边细竖线）[OK]")

    # 自适应分缝断横桥：合成两个被底部同色横条焊成一块的数字，
    # 必须切开成 2 个字，且顶部数字笔画不被横桥清除逻辑误删
    from hearth_height_overlay.recognizer import _split_two_digits_adaptive
    band = np.zeros((42, 90), np.uint8)
    # 左数字（竖条）位于列 18-24，右数字（竖条）位于列 40-46，行 4-30
    band[4:30, 18:25] = 1
    band[4:30, 40:47] = 1
    # 底部装饰横条把两者焊连（行 32-35，横跨两字且穿过中间间隙）
    band[32:36, 18:47] = 1
    win_x0 = 0
    digit_w = 35.0
    # 理论两字中界落在两竖条之间的间隙（约列 32）
    cx = 32.0
    parts = _split_two_digits_adaptive(band, win_x0, cx, digit_w)
    assert len(parts) == 2, f"横桥未断开，应得2个字，实际{len(parts)}"
    for part in parts:
        ph = int((part > 0).any(axis=1).sum())
        # 每个数字顶部主体（约26行）必须保留，不能被断桥误删
        assert ph >= 22, f"数字主体被误删，剩余高度{ph}"
    print("自适应分缝断横桥（保留数字主体）[OK]")

    # 空切片防护：分缝落在墨迹边缘时曾切出宽 0 子图，触发
    # cv2 connectedComponentsWithStats 的 !img.empty() 断言，learn 脚本整批中断
    edge = np.zeros((42, 60), np.uint8)
    edge[4:30, 2:8] = 1        # 墨迹紧贴左缘
    edge[32:36, 2:55] = 1      # 底部横条一路连到右缘
    parts_edge = _split_two_digits_adaptive(edge, 0, 55.0, 30.0)
    assert isinstance(parts_edge, list), "贴边墨迹必须安全返回列表而不是抛异常"
    empty = np.zeros((42, 60), np.uint8)
    assert _split_two_digits_adaptive(empty, 0, 30.0, 30.0) == [], "空带应返回空列表"
    print("自适应分缝空切片防护（learn 不再中断）[OK]")

    # 校准偏移：set_calibration 后识别框必须平移；把图像内容与识别框同步
    # 反向平移相同像素，识别结果应保持不变（证明框与实际切分用的是同一几何）
    from hearth_height_overlay import recognizer as rc
    h3 = bgr3.shape[0]
    rects0 = rc.slot_roi_rects(w0, h3)
    x0_before, y0_before = rects0[0]["window"][0], rects0[0]["window"][1]
    tdx, tdy = 0.004, -0.003
    rc.set_calibration(tdx, tdy)
    rects1 = rc.slot_roi_rects(w0, h3)
    assert rects1[0]["window"][0] - x0_before == round(tdx * w0), "识别框未随校准横向平移"
    assert rects1[0]["window"][1] - y0_before == round(tdy * h3), "识别框未随校准纵向平移"

    shift_x, shift_y = round(tdx * w0), round(tdy * h3)
    moved = np.zeros_like(bgr3)
    sy0, sy1 = max(0, shift_y), min(h3, h3 + shift_y)
    sx0, sx1 = max(0, shift_x), min(w0, w0 + shift_x)
    dy0, dy1 = max(0, -shift_y), min(h3, h3 - shift_y)
    dx0, dx1 = max(0, -shift_x), min(w0, w0 - shift_x)
    moved[sy0:sy1, sx0:sx1] = bgr3[dy0:dy1, dx0:dx1]
    r3c = rec.read_screen(moved)
    assert [r.hp for r in r3c] == truth3, f"图像与识别框同步平移后结果改变：{[r.hp for r in r3c]}"
    rc.set_calibration(0.0, 0.0)
    print("识别区校准偏移（框与切分联动、同步平移等价）[OK]")

    print("\n" + ("全部通过 [OK]" if all_ok else "存在识别错误 [FAIL]"))
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
