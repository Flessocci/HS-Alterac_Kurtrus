"""生成一张"某个随从本轮识别不到"的演示截图，用于预览"沿用上一次结果"效果。

做法：把第 6 个随从的血量数字用周围的背景色盖掉，模拟识别区没套住数字 / 本轮没读出数字。
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
from hearth_height_overlay.recognizer import slot_roi_rects  # noqa: E402

SRC = os.path.join(ROOT, "screenshots", "sample4.png")
DST = os.path.join(ROOT, "_work", "sample4_no_slot6.png")


def main() -> None:
    img = cv2.imread(SRC)
    if img is None:
        raise SystemExit("读不到 %s" % SRC)
    h, w = img.shape[:2]
    rects = slot_roi_rects(w, h)
    x0, y0, x1, y1 = rects[5]["window"]
    pad = 14
    x0p, y0p = max(0, x0 - pad), max(0, y0 - pad)
    x1p, y1p = min(w, x1 + pad), min(h, y1 + pad)
    border = np.concatenate([
        img[y0p:y1p, x0p:x0p + 3].reshape(-1, 3),
        img[y0p:y1p, x1 - 2:x1 + 1].reshape(-1, 3),
        img[y0p:y0p + 3, x0p:x1p].reshape(-1, 3),
        img[y1 - 2:y1 + 1, x0p:x1p].reshape(-1, 3),
    ])
    color = tuple(int(c) for c in np.median(border, axis=0))
    cv2.rectangle(img, (x0 - 2, y0 - 2), (x1 + 2, y1 + 2), color, -1)
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    cv2.imwrite(DST, img)
    print("已生成：%s（第 6 槽数字已抹去，填充色 %s）" % (DST, color))


if __name__ == "__main__":
    main()
