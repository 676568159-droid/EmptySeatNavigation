"""图像增强脚本（成员4 / 数据工程）。

- 仅对训练集做增强：亮度、对比度、水平翻转；水平翻转时同步修正 YOLO
  标注框的 x_center（1 - x_center）。
- 验证集 / 测试集不增强，从 v1 原样复制到 v2，保证评测口径一致。
- 训练集图片若缺少标注，直接判失败并以非零退出码结束，不伪造空标注。

目录约定（YOLO 风格）：
    输入: src_root/<split>/images, src_root/<split>/labels
    输出: dst_root/<split>/images, dst_root/<split>/labels

用法：
    python scripts/augment.py
    python scripts/augment.py --src-root data/datasets/v1 --dst-root data/datasets/v2 --force
"""

import argparse
import os
import shutil
import sys

try:
    from PIL import Image, ImageEnhance
except ImportError:
    Image = None

IMG_EXTS = (".jpg", ".jpeg", ".png")
SPLITS = ("train", "val", "test")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.path.join(BASE_DIR, "data", "datasets", "v1")
DEFAULT_DST = os.path.join(BASE_DIR, "data", "datasets", "v2")


def _flip_label(label_path: str, out_path: str) -> None:
    """水平翻转标注：x_center 取 1 - x_center，其余字段不变。"""
    lines_out = []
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


def _copy_split(src_root: str, dst_root: str, split: str) -> None:
    """原样复制某个 split 的图片与标注（用于 val/test）。"""
    src_img = os.path.join(src_root, split, "images")
    src_label = os.path.join(src_root, split, "labels")
    dst_img = os.path.join(dst_root, split, "images")
    dst_label = os.path.join(dst_root, split, "labels")
    os.makedirs(dst_img, exist_ok=True)
    os.makedirs(dst_label, exist_ok=True)

    if not os.path.isdir(src_img):
        print(f"[提示] {split} 无图片目录，跳过复制: {src_img}")
        return

    for fname in sorted(os.listdir(src_img)):
        if not fname.lower().endswith(IMG_EXTS):
            continue
        shutil.copy(os.path.join(src_img, fname), dst_img)
        base, _ = os.path.splitext(fname)
        label_file = base + ".txt"
        src_lab = os.path.join(src_label, label_file)
        if os.path.exists(src_lab):
            shutil.copy(src_lab, os.path.join(dst_label, label_file))


def augment_one(img_path: str, label_path: str, out_img_dir: str,
                out_label_dir: str, base_name: str) -> None:
    img = Image.open(img_path)

    # 原图
    img.save(os.path.join(out_img_dir, f"{base_name}_orig.jpg"))
    shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_orig.txt"))

    # 亮度
    bright = ImageEnhance.Brightness(img).enhance(1.2)
    bright.save(os.path.join(out_img_dir, f"{base_name}_bright.jpg"))
    shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_bright.txt"))

    # 对比度
    contrast = ImageEnhance.Contrast(img).enhance(1.3)
    contrast.save(os.path.join(out_img_dir, f"{base_name}_contrast.jpg"))
    shutil.copy(label_path, os.path.join(out_label_dir, f"{base_name}_contrast.txt"))

    # 水平翻转（同步翻转标注）
    flip = img.transpose(Image.FLIP_LEFT_RIGHT)
    flip.save(os.path.join(out_img_dir, f"{base_name}_flip.jpg"))
    _flip_label(label_path, os.path.join(out_label_dir, f"{base_name}_flip.txt"))


def augment_train(src_root: str, dst_root: str) -> int:
    src_img = os.path.join(src_root, "train", "images")
    src_label = os.path.join(src_root, "train", "labels")
    dst_img = os.path.join(dst_root, "train", "images")
    dst_label = os.path.join(dst_root, "train", "labels")
    os.makedirs(dst_img, exist_ok=True)
    os.makedirs(dst_label, exist_ok=True)

    if not os.path.isdir(src_img):
        print("[错误] 未找到训练集图片目录，请先运行 split_dataset.py。")
        return 1

    # 先校验训练集标注齐全，缺失直接失败，不伪造空标注
    missing = []
    for fname in sorted(os.listdir(src_img)):
        if not fname.lower().endswith(IMG_EXTS):
            continue
        base, _ = os.path.splitext(fname)
        if not os.path.exists(os.path.join(src_label, base + ".txt")):
            missing.append(fname)
    if missing:
        print(f"[错误] {len(missing)} 张训练图片缺少标注：")
        for f in missing[:20]:
            print(f"       - {f}")
        return 1

    count = 0
    for fname in sorted(os.listdir(src_img)):
        if not fname.lower().endswith(IMG_EXTS):
            continue
        base, _ = os.path.splitext(fname)
        augment_one(os.path.join(src_img, fname),
                    os.path.join(src_label, base + ".txt"),
                    dst_img, dst_label, base)
        count += 1

    print(f"[完成] 增强 {count} 张训练样本 -> {dst_img}")
    return 0


def main() -> int:
    if Image is None:
        print("[错误] 缺少依赖 Pillow，请先运行: pip install Pillow")
        return 1

    parser = argparse.ArgumentParser(description="训练集图像增强，val/test 原样复制")
    parser.add_argument("--src-root", default=DEFAULT_SRC)
    parser.add_argument("--dst-root", default=DEFAULT_DST)
    parser.add_argument("--force", action="store_true",
                        help="输出目录已存在时先清空 train/val/test 再重建")
    args = parser.parse_args()

    if args.force and os.path.exists(args.dst_root):
        shutil.rmtree(args.dst_root)

    if augment_train(args.src_root, args.dst_root) != 0:
        return 1

    # val / test 不增强，原样复制到 v2，统一评测来源
    for split in ("val", "test"):
        _copy_split(args.src_root, args.dst_root, split)

    print(f"[全部完成] v2 数据集 -> {args.dst_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
