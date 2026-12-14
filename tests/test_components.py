"""同色连通区识别专项测试（合成图，不依赖真实截图）。

覆盖新流程的关键性质：
1. ``build_color_masks`` 的配色开关（三种全关时回退绿色）；
2. **同色才相连**：两个绿色数字紧贴会连成一块，而绿色数字与紧邻的红色块
   不会连成一块（各走各的掩码）——这正是 1↔7、5↔3、0↔6 抖动的根源；
3. **碰边剔除**：比数字高的同色块（红箭头高 32px）在窄窗里顶到上下边界被丢；
4. **面积门槛**：几十像素的抓屏噪点被丢；
5. **超宽保护**：过宽的块（两字粘连 / 多余墨迹）被丢；
6. 一位数 / 两位数字按连通区块数判定，不需要任何分缝。

运行：
    cd 项目根目录
    python tests/test_components.py
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay import recognizer as R  # noqa: E402

H, W = 1009, 1920
GREEN = (0, 255, 0)      # BGR：HSV H=60 -> 命中绿色
WHITE = (255, 255, 255)  # BGR：HSV S=0,V=255 -> 命中白色
RED = (0, 0, 255)        # BGR：HSV H=0 -> 命中红色

_cx, _ = R.slot_center(0, W, H)
_band_y0, _band_y1 = R.slot_digit_band(W, H, 0)
YC = (_band_y0 + _band_y1) // 2


def blank():
    return np.zeros((H, W, 3), np.uint8)


def rect(img, cx, cy, w, h, color):
    x0, y0 = int(cx - w // 2), int(cy - h // 2)
    cv2.rectangle(img, (x0, y0), (x0 + w - 1, y0 + h - 1), color, -1)


def count(img, masks, slot=0):
    if isinstance(masks, np.ndarray):
        masks = [masks]
    return len(R.extract_slot_glyphs(masks, slot))


def main():
    ok = True

    # 1. 配色开关
    im = blank()
    assert len(R.build_color_masks(im, True, True, True)) == 3
    assert len(R.build_color_masks(im, True, True, False)) == 2
    assert len(R.build_color_masks(im, False, True, False)) == 1
    assert len(R.build_color_masks(im, False, False, False)) == 1, "全关应回退绿色"
    print("配色开关（含全关回退绿色）[OK]")

    # 2a. 两个绿色数字 -> 2 块
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, GREEN)
    rect(im, _cx + 6, YC, 12, 22, GREEN)
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 2, "两个分离的绿色数字应得 2 块"
    print("两位数 -> 2 块 [OK]")

    # 2b. 同色相邻 -> 连成 1 块（证明连通区只认是否相接）
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, GREEN)
    rect(im, _cx - 2, YC, 12, 22, GREEN)
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 1, "紧贴的同色块应连成 1 块"
    print("同色相邻 -> 连成 1 块 [OK]")

    # 2c. 异色相邻 -> 绿掩码里仍只有绿数字（红块不进绿掩码）
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, GREEN)
    rect(im, _cx - 2, YC, 12, 22, RED)
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 1, "红块不应出现在绿掩码里"
    print("异色相邻 -> 红块不进绿掩码 [OK]")

    # 3. 碰边剔除：绿数字 + 更高的红块（模拟血条箭头），红块在窄窗碰边被丢
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, GREEN)
    rect(im, _cx + 6, YC, 12, 22, GREEN)
    rect(im, _cx - 4, YC, 11, 32, RED)  # 比数字高，横跨两数字之间
    gm, rm = R.build_color_masks(im, True, False, True)
    assert count(im, [gm]) == 2, "绿掩码应只有两个数字"
    assert count(im, [gm, rm]) == 2, "更高的红块应在窄窗碰边被剔除"
    print("碰边剔除（红箭头不干扰）[OK]")

    # 4. 面积门槛：几十像素的噪点被丢
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, GREEN)
    rect(im, _cx + 6, YC, 12, 22, GREEN)
    rect(im, _cx + 30, YC, 4, 4, GREEN)  # 约 16 像素的噪点
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 2, "噪点应被面积门槛挡掉"
    print("面积门槛剔除噪点 [OK]")

    # 5. 超宽保护：明显过宽的块被丢
    im = blank()
    rect(im, _cx, YC, 40, 22, GREEN)  # 40px 宽 > digit_w*0.95
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 0, "过宽的块应被丢弃"
    print("超宽保护 [OK]")

    # 6. 一位数 -> 1 块
    im = blank()
    rect(im, _cx, YC, 12, 22, GREEN)
    mg = R.build_color_masks(im, True, False, False)[0]
    assert count(im, [mg]) == 1, "一位数应得 1 块"
    print("一位数 -> 1 块 [OK]")

    # 7. 白色数字也能识别（只开白色）
    im = blank()
    rect(im, _cx - 14, YC, 12, 22, WHITE)
    rect(im, _cx + 6, YC, 12, 22, WHITE)
    mw = R.build_color_masks(im, False, True, False)[0]
    assert count(im, [mw]) == 2, "白色两位数应得 2 块"
    print("白色数字（只开白色）[OK]")

    print("\n" + ("同色连通区测试全部通过 [OK]" if ok else "存在失败 [FAIL]"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
