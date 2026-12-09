"""图像增强脚本（成员4 / 数据工程）。

- 仅对训练集做增强：亮度、对比度、水平翻转；水平翻转时同步修正 YOLO
  标注框的 x_center（1 - x_center）。
- 验证集 / 测试集不增强，从 v1 原样复制到 v2，保证评测口径一致。
- 输入校验前置：train/val/test 目录与每张图片的同名标注必须存在
  （真实存在的空 .txt 表示图中无人，合法）；缺失则非零退出，不伪造空标注。
- 路径安全：源目录与输出目录重叠（相同、互为上下级或包含）时直接拒绝，
  任何失败路径都不会删除输入；--force 也只清理输出目录下的 split 子目录。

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


def _real(path: str) -> str:
    return os.path.realpath(os.path.abspath(path))


def _is_subpath(child: str, parent: str) -> bool:
    """child 是否等于 parent 或位于 parent 之内（按绝对/解析路径）。"""
    child_r, parent_r = _real(child), _real(parent)
    if child_r == parent_r:
        return True
    return child_r.startswith(parent_r.rstrip(os.sep) + os.sep)


def _overlap(src_root: str, dst_root: str) -> bool:
    """源与输出是否存在路径重叠（任一方向互为包含或相等）。"""
    return _is_subpath(src_root, dst_root) or _is_subpath(dst_root, src_root)


def _list_images(img_dir: str):
    return [f for f in os.listdir(img_dir) if f.lower().endswith(IMG_EXTS)]


def _validate_split(src_root: str, split: str):
    """校验某个 split 的图片目录与标注齐全。

    返回 (图片文件名列表, 错误信息列表)。标注缺失计入错误；空 .txt 合法。
    """
    src_img = os.path.join(src_root, split, "images")
    src_label = os.path.join(src_root, split, "labels")
    errors = []

    if not os.path.isdir(src_img):
        errors.append(f"{split} 图片目录不存在: {src_img}")
        return [], errors
    if not os.path.isdir(src_label):
        errors.append(f"{split} 标注目录不存在: {src_label}")
        return [], errors

    images = sorted(_list_images(src_img))
    if not images:
        errors.append(f"{split} 图片目录为空: {src_img}")

    missing = []
    for fname in images:
        base, _ = os.path.splitext(fname)
        if not os.path.exists(os.path.join(src_label, base + ".txt")):
            missing.append(fname)
    if missing:
        errors.append(f"{split} 有 {len(missing)} 张图片缺少标注: " + ", ".join(missing[:20]))
    return images, errors


def _clean_output(dst_root: str) -> None:
    """--force 重建：只删除输出目录下的 split 子目录，不触碰其他文件。"""
    for split in SPLITS:
        p = os.path.join(dst_root, split)
        if os.path.exists(p):
            shutil.rmtree(p)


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


def _copy_split(src_root: str, dst_root: str, split: str, images: list) -> None:
    """原样复制某个 split 的图片与标注（调用前已校验标注齐全）。"""
    src_img = os.path.join(src_root, split, "images")
    src_label = os.path.join(src_root, split, "labels")
    dst_img = os.path.join(dst_root, split, "images")
    dst_label = os.path.join(dst_root, split, "labels")
    os.makedirs(dst_img, exist_ok=True)
    os.makedirs(dst_label, exist_ok=True)

    for fname in images:
        shutil.copy(os.path.join(src_img, fname), dst_img)
        base, _ = os.path.splitext(fname)
        shutil.copy(os.path.join(src_label, base + ".txt"),
                    os.path.join(dst_label, base + ".txt"))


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


def _augment_train(src_root: str, dst_root: str, train_images: list) -> int:
    src_img = os.path.join(src_root, "train", "images")
    src_label = os.path.join(src_root, "train", "labels")
    dst_img = os.path.join(dst_root, "train", "images")
    dst_label = os.path.join(dst_root, "train", "labels")
    os.makedirs(dst_img, exist_ok=True)
    os.makedirs(dst_label, exist_ok=True)

    for fname in train_images:
        base, _ = os.path.splitext(fname)
        augment_one(os.path.join(src_img, fname),
                    os.path.join(src_label, base + ".txt"),
                    dst_img, dst_label, base)

    print(f"[完成] 增强 {len(train_images)} 张训练样本 -> {dst_img}")
    return 0


def main() -> int:
    if Image is None:
        print("[错误] 缺少依赖 Pillow，请先运行: pip install Pillow")
        return 1

    parser = argparse.ArgumentParser(description="训练集图像增强，val/test 原样复制")
    parser.add_argument("--src-root", default=DEFAULT_SRC)
    parser.add_argument("--dst-root", default=DEFAULT_DST)
    parser.add_argument("--force", action="store_true",
                        help="输出目录已存在时只清空 train/val/test 子目录再重建")
    args = parser.parse_args()

    src_root, dst_root = args.src_root, args.dst_root

    # 1) 路径重叠保护：拒绝任何会让清理/写入触及输入的布局
    if _overlap(src_root, dst_root):
        print(f"[错误] 源目录与输出目录重叠，拒绝执行以避免删除输入：\n"
              f"       src: {_real(src_root)}\n       dst: {_real(dst_root)}")
        return 1

    # 2) 输出目录策略：非空且未 --force 时拒绝，避免残留旧样本
    if os.path.isdir(dst_root) and os.listdir(dst_root) and not args.force:
        print(f"[错误] 输出目录已存在且非空: {dst_root}\n"
              "       为避免残留旧文件，请确认后加 --force 重建。")
        return 1

    # 3) 输入前置校验：train/val/test 目录与标注齐全，任一失败即退出，不写半成品
    validated = {}
    all_errors = []
    for split in SPLITS:
        images, errors = _validate_split(src_root, split)
        validated[split] = images
        all_errors.extend(errors)
    if all_errors:
        print("[错误] 输入数据集校验未通过：")
        for e in all_errors:
            print(f"       - {e}")
        return 1

    # 4) 校验通过后再清理输出并写入
    if args.force:
        _clean_output(dst_root)

    if _augment_train(src_root, dst_root, validated["train"]) != 0:
        return 1

    # val / test 不增强，原样复制到 v2，统一评测来源
    for split in ("val", "test"):
        _copy_split(src_root, dst_root, split, validated[split])

    print(f"[全部完成] v2 数据集 -> {dst_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
