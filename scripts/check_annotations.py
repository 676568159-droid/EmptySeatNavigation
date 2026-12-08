"""标注校验脚本（成员4 / 数据工程）。

检查标注文件是否齐全、格式是否合法（YOLO 风格：class x_center y_center w h，
5 个字段，坐标归一化到 0~1）。在划分数据集、交付给成员2/3 之前先跑一遍。

退出码：
    0  全部通过（含合法的空标注文件，表示图中无人）
    1  存在缺失标注 / 格式错误 / 坐标越界，或目录不存在

用法：
    python scripts/check_annotations.py
    python scripts/check_annotations.py --img-dir data/datasets/frames --label-dir data/datasets/annotations
"""

import argparse
import os
import sys

IMG_EXTS = (".jpg", ".jpeg", ".png")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_IMG_DIR = os.path.join(BASE_DIR, "data", "datasets", "frames")
DEFAULT_LABEL_DIR = os.path.join(BASE_DIR, "data", "datasets", "annotations")


def check_annotations(img_dir: str, label_dir: str) -> bool:
    ok = True
    if not os.path.isdir(img_dir):
        print(f"[错误] 图片目录不存在: {img_dir}")
        return False
    if not os.path.isdir(label_dir):
        print(f"[错误] 标注目录不存在: {label_dir}")
        return False

    for img_name in sorted(os.listdir(img_dir)):
        if not img_name.lower().endswith(IMG_EXTS):
            continue
        base, _ = os.path.splitext(img_name)
        txt_name = base + ".txt"
        txt_path = os.path.join(label_dir, txt_name)

        if not os.path.exists(txt_path):
            print(f"[缺失标注] {img_name}")
            ok = False
            continue

        with open(txt_path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) != 5:
                    print(f"[格式错误] {txt_name}:{line_no} 字段数={len(parts)} -> {line}")
                    ok = False
                    continue
                try:
                    cls = parts[0]
                    xc, yc, bw, bh = (float(v) for v in parts[1:])
                except ValueError:
                    print(f"[格式错误] {txt_name}:{line_no} 坐标非数字 -> {line}")
                    ok = False
                    continue
                if not cls.isdigit():
                    print(f"[格式错误] {txt_name}:{line_no} 类别编号非整数 -> {line}")
                    ok = False
                    continue
                if not (0 <= xc <= 1 and 0 <= yc <= 1 and 0 < bw <= 1 and 0 < bh <= 1):
                    print(f"[越界] {txt_name}:{line_no} 坐标超出 0~1 -> {line}")
                    ok = False

    if ok:
        print("[通过] 全部标注校验通过")
    else:
        print("[未通过] 存在上述问题，请修正后重新校验")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 YOLO 标注文件")
    parser.add_argument("--img-dir", default=DEFAULT_IMG_DIR)
    parser.add_argument("--label-dir", default=DEFAULT_LABEL_DIR)
    args = parser.parse_args()
    return 0 if check_annotations(args.img_dir, args.label_dir) else 1


if __name__ == "__main__":
    sys.exit(main())
