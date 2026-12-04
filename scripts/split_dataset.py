"""数据集划分脚本（成员4 / 数据工程）。

把标注好的帧图片与对应标注文件按比例切分为 train / val / test，
输出到 data/datasets/v1，作为原始划分数据集。

目录约定（YOLO 风格）：
    源图片目录:  img_dir/*.jpg|*.png
    源标注目录:  label_dir/<同名>.txt
    输出:        dst_root/<split>/images, dst_root/<split>/labels

用法：
    python scripts/split_dataset.py
    python scripts/split_dataset.py --train 0.7 --val 0.2 --seed 42
"""

import argparse
import os
import random
import shutil

IMG_EXTS = (".jpg", ".jpeg", ".png")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_IMG_DIR = os.path.join(BASE_DIR, "data", "datasets", "frames")
DEFAULT_LABEL_DIR = os.path.join(BASE_DIR, "data", "datasets", "annotations")
DEFAULT_DST_ROOT = os.path.join(BASE_DIR, "data", "datasets", "v1")


def list_images(img_dir: str):
    return [f for f in os.listdir(img_dir) if f.lower().endswith(IMG_EXTS)]


def split_data(src_img_dir: str, src_label_dir: str, dst_root: str,
              train_ratio: float, val_ratio: float, seed: int) -> None:
    random.seed(seed)
    images = sorted(list_images(src_img_dir))
    if not images:
        print("[提示] 源图片目录为空，请先抽帧并完成标注。")
        return

    random.shuffle(images)
    n = len(images)
    n_train = int(n * train_ratio)
    n_val = int(n * val_ratio)

    splits = {
        "train": images[:n_train],
        "val": images[n_train:n_train + n_val],
        "test": images[n_train + n_val:],
    }

    for split, files in splits.items():
        img_out = os.path.join(dst_root, split, "images")
        label_out = os.path.join(dst_root, split, "labels")
        os.makedirs(img_out, exist_ok=True)
        os.makedirs(label_out, exist_ok=True)

        for f in files:
            shutil.copy(os.path.join(src_img_dir, f), img_out)
            base, _ = os.path.splitext(f)
            label_file = base + ".txt"
            label_path = os.path.join(src_label_dir, label_file)
            if os.path.exists(label_path):
                shutil.copy(label_path, label_out)
            else:
                # 保留空标注文件占位，避免训练时漏读
                open(os.path.join(label_out, label_file), "w").close()

    print(f"[完成] 划分结果 -> {dst_root}")
    for split, files in splits.items():
        print(f"  {split}: {len(files)} 张")


def main() -> None:
    parser = argparse.ArgumentParser(description="划分 train/val/test 数据集")
    parser.add_argument("--img-dir", default=DEFAULT_IMG_DIR)
    parser.add_argument("--label-dir", default=DEFAULT_LABEL_DIR)
    parser.add_argument("--dst-root", default=DEFAULT_DST_ROOT)
    parser.add_argument("--train", type=float, default=0.7, help="训练集比例")
    parser.add_argument("--val", type=float, default=0.2, help="验证集比例")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if args.train + args.val >= 1.0:
        raise ValueError("train + val 必须小于 1，剩余比例作为 test")

    split_data(args.img_dir, args.label_dir, args.dst_root,
               args.train, args.val, args.seed)


if __name__ == "__main__":
    main()
