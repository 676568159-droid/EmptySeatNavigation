"""图像增强脚本（成员4 / 数据工程）。

仅对训练集做增强，验证集 / 测试集保持原样。增强方式：亮度、对比度、
水平翻转；水平翻转时同步修正 YOLO 标注框的 x_center（1 - x_center）。

输入约定（YOLO 风格）：
    src_root/<split>/images, src_root/<split>/labels
输出：
    dst_root/train/images, dst_root/train/labels

用法：
    python scripts/augment.py
    python scripts/augment.py --src-root data/datasets/v1 --dst-root data/datasets/v2
"""

import argparse
import os
import shutil

try:
    from PIL import Image, ImageEnhance
except ImportError:
    Image = None

IMG_EXTS = (".jpg", ".jpeg", ".png")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.path.join(BASE_DIR, "data", "datasets", "v1")
DEFAULT_DST = os.path.join(BASE_DIR, "data", "datasets", "v2")


def _flip_label(label_path: str, out_path: str) -> None:
    """水平翻转标注：x_center 取 1 - x_center，其余字段不变。"""
    lines_out = []
    if os.path.exists(label_path):
        with open(label_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) != 5:
                    continue
                cls, xc, yc, bw, bh = parts
                xc = f"{1.0 - float(xc):.6f}"
                lines_out.append(f"{cls} {xc} {yc} {bw} {bh}")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_out))


def augment_one(img_path: str, label_path: str, out_img_dir: str,
                out_label_dir: str, base_name: str) -> None:
    if Image is None:
        raise RuntimeError("缺少依赖 Pillow，请先运行: pip install Pillow")

    img = Image.open(img_path)

    # 原图
    img.save(os.path.join(out_img_dir, f"{base_name}_orig.jpg"))
    if os.path.exists(label_path):
        shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_orig.txt"))

    # 亮度
    bright = ImageEnhance.Brightness(img).enhance(1.2)
    bright.save(os.path.join(out_img_dir, f"{base_name}_bright.jpg"))
    if os.path.exists(label_path):
        shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_bright.txt"))

    # 对比度
    contrast = ImageEnhance.Contrast(img).enhance(1.3)
    contrast.save(os.path.join(out_img_dir, f"{base_name}_contrast.jpg"))
    if os.path.exists(label_path):
        shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_contrast.txt"))

    # 水平翻转（同步翻转标注）
    flip = img.transpose(Image.FLIP_LEFT_RIGHT)
    flip.save(os.path.join(out_img_dir, f"{base_name}_flip.jpg"))
    _flip_label(label_path, os.path.join(out_label_dir, f"{base_name}_flip.txt"))


def main() -> None:
    parser = argparse.ArgumentParser(description="训练集图像增强")
    parser.add_argument("--src-root", default=DEFAULT_SRC)
    parser.add_argument("--dst-root", default=DEFAULT_DST)
    args = parser.parse_args()

    src_img = os.path.join(args.src_root, "train", "images")
    src_label = os.path.join(args.src_root, "train", "labels")
    dst_img = os.path.join(args.dst_root, "train", "images")
    dst_label = os.path.join(args.dst_root, "train", "labels")
    os.makedirs(dst_img, exist_ok=True)
    os.makedirs(dst_label, exist_ok=True)

    if not os.path.isdir(src_img):
        print("[提示] 未找到训练集图片目录，请先运行 split_dataset.py。")
        return

    count = 0
    for fname in sorted(os.listdir(src_img)):
        if not fname.lower().endswith(IMG_EXTS):
            continue
        base, _ = os.path.splitext(fname)
        img_p = os.path.join(src_img, fname)
        lab_p = os.path.join(src_label, base + ".txt")
        augment_one(img_p, lab_p, dst_img, dst_label, base)
        count += 1

    print(f"[完成] 增强 {count} 张训练样本 -> {dst_img}")


if __name__ == "__main__":
    main()
