"""数据集划分脚本（成员4 / 数据工程）。

把标注好的帧图片与对应标注文件按比例切分为 train / val / test，
输出到 data/datasets/v1，作为原始划分数据集。

可靠性说明：
- 每张图片必须在源标注目录存在同名 .txt（允许内容为空，表示图中无人）；
  标注缺失直接判失败并以非零退出码结束，不会伪造空标注文件；
- 输出目录若已存在且非空，默认拒绝覆盖，避免残留旧文件导致同一图片
  出现在多个 split；加 --force 只清空 train/val/test 子目录再重建；
- 划分后校验 train/val/test 文件名两两不相交。

目录约定（YOLO 风格）：
    源图片目录:  img_dir/*.jpg|*.png
    源标注目录:  label_dir/<同名>.txt
    输出:        dst_root/<split>/images, dst_root/<split>/labels

用法：
    python scripts/split_dataset.py
    python scripts/split_dataset.py --train 0.7 --val 0.2 --seed 42 --force
"""

import argparse
import math
import os
import random
import shutil
import sys

IMG_EXTS = (".jpg", ".jpeg", ".png")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_IMG_DIR = os.path.join(BASE_DIR, "data", "datasets", "frames")
DEFAULT_LABEL_DIR = os.path.join(BASE_DIR, "data", "datasets", "annotations")
DEFAULT_DST_ROOT = os.path.join(BASE_DIR, "data", "datasets", "v1")


def list_images(img_dir: str):
    return [f for f in os.listdir(img_dir) if f.lower().endswith(IMG_EXTS)]


def _real(path: str) -> str:
    return os.path.realpath(os.path.abspath(path))


def _is_subpath(child: str, parent: str) -> bool:
    child_r, parent_r = _real(child), _real(parent)
    if child_r == parent_r:
        return True
    return child_r.startswith(parent_r.rstrip(os.sep) + os.sep)


def _overlap(*paths: str) -> bool:
    """任意两个路径是否存在包含/相等重叠。"""
    for i, a in enumerate(paths):
        for b in paths[i + 1:]:
            if _is_subpath(a, b) or _is_subpath(b, a):
                return True
    return False


def _validate_ratios(train: float, val: float) -> str | None:
    """校验 train/val 比例合法；返回错误信息，合法时返回 None。

    规则：必须是有限数值（排除 NaN / inf）、不能为负、train+val<1
    （剩余比例作为 test）。
    """
    if not (math.isfinite(train) and math.isfinite(val)):
        return "train/val 比例必须为有限数值（不能是 NaN 或无穷大）"
    if train < 0 or val < 0:
        return "train/val 比例不能为负数"
    if train + val >= 1.0:
        return "train + val 必须小于 1，剩余比例作为 test"
    return None


def _prepare_output(dst_root: str, force: bool) -> bool:
    """准备输出目录：非空且未 --force 则拒绝；--force 只清空 split 子目录。"""
    if os.path.exists(dst_root):
        if not force:
            print(f"[错误] 输出目录已存在且非空: {dst_root}")
            print("       为避免残留旧文件导致跨 split 重复，请确认后加 --force 重建。")
            return False
        for split in ("train", "val", "test"):
            p = os.path.join(dst_root, split)
            if os.path.exists(p):
                shutil.rmtree(p)
    os.makedirs(dst_root, exist_ok=True)
    return True


def split_data(src_img_dir: str, src_label_dir: str, dst_root: str,
               train_ratio: float, val_ratio: float, seed: int, force: bool) -> int:
    # 路径重叠保护：拒绝任何会让清理/写入触及输入的布局
    if _overlap(src_img_dir, src_label_dir, dst_root):
        print("[错误] 源目录与输出目录存在重叠，拒绝执行以避免删除输入：")
        print(f"       img: {_real(src_img_dir)}")
        print(f"       label: {_real(src_label_dir)}")
        print(f"       dst: {_real(dst_root)}")
        return 1

    ratio_err = _validate_ratios(train_ratio, val_ratio)
    if ratio_err:
        print(f"[错误] {ratio_err}")
        return 1

    if not os.path.isdir(src_img_dir):
        print(f"[错误] 图片目录不存在: {src_img_dir}")
        return 1
    if not os.path.isdir(src_label_dir):
        print(f"[错误] 标注目录不存在: {src_label_dir}")
        return 1

    images = sorted(list_images(src_img_dir))
    if not images:
        print("[错误] 源图片目录为空，请先抽帧并完成标注。")
        return 1

    # 1) 标注齐全性校验：缺失标注直接失败，不伪造空文件
    missing = []
    for f in images:
        base, _ = os.path.splitext(f)
        label_path = os.path.join(src_label_dir, base + ".txt")
        if not os.path.exists(label_path):
            missing.append(f)
    if missing:
        print(f"[错误] {len(missing)} 张图片缺少标注文件（未标注，不能当作无人）：")
        for f in missing[:20]:
            print(f"       - {f}")
        if len(missing) > 20:
            print(f"       … 其余 {len(missing) - 20} 张略")
        return 1

    if not _prepare_output(dst_root, force):
        return 1

    random.seed(seed)
    random.shuffle(images)
    n = len(images)
    n_train = int(n * train_ratio)
    n_val = int(n * val_ratio)

    splits = {
        "train": images[:n_train],
        "val": images[n_train:n_train + n_val],
        "test": images[n_train + n_val:],
    }

    # 2) 校验每张图只属于一个集合（防御性断言）
    seen = {}
    for split, files in splits.items():
        for f in files:
            if f in seen:
                print(f"[错误] 图片同时出现在 {seen[f]} 和 {split}: {f}")
                return 1
            seen[f] = split

    for split, files in splits.items():
        img_out = os.path.join(dst_root, split, "images")
        label_out = os.path.join(dst_root, split, "labels")
        os.makedirs(img_out, exist_ok=True)
        os.makedirs(label_out, exist_ok=True)

        for f in files:
            shutil.copy(os.path.join(src_img_dir, f), img_out)
            base, _ = os.path.splitext(f)
            label_file = base + ".txt"
            # 走到这里标注文件一定存在；空文件原样复制，表示图中无人
            shutil.copy(os.path.join(src_label_dir, label_file),
                        os.path.join(label_out, label_file))

    print(f"[完成] 划分结果 -> {dst_root}")
    for split, files in splits.items():
        print(f"  {split}: {len(files)} 张")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="划分 train/val/test 数据集")
    parser.add_argument("--img-dir", default=DEFAULT_IMG_DIR)
    parser.add_argument("--label-dir", default=DEFAULT_LABEL_DIR)
    parser.add_argument("--dst-root", default=DEFAULT_DST_ROOT)
    parser.add_argument("--train", type=float, default=0.7, help="训练集比例")
    parser.add_argument("--val", type=float, default=0.2, help="验证集比例")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force", action="store_true",
                        help="输出目录非空时先清空再重建（谨慎使用）")
    args = parser.parse_args()

    ratio_err = _validate_ratios(args.train, args.val)
    if ratio_err:
        print(f"[错误] {ratio_err}")
        return 1

    return split_data(args.img_dir, args.label_dir, args.dst_root,
                      args.train, args.val, args.seed, args.force)


if __name__ == "__main__":
    sys.exit(main())
