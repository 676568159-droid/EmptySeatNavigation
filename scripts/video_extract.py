"""视频抽帧脚本（成员4 / 数据工程）。

从 data/raw 下的原始视频按固定间隔抽帧，输出到 data/datasets/frames，
供后续人工标注与数据集划分使用。

用法：
    python scripts/video_extract.py
    python scripts/video_extract.py --interval 10 --video data/raw/canteen.mp4
"""

import argparse
import os
import glob

try:
    import cv2
except ImportError:
    cv2 = None

# 以仓库根目录为基准，脚本位于 scripts/ 下
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RAW_DIR = os.path.join(BASE_DIR, "data", "raw")
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "data", "datasets", "frames")


def extract_frames(video_path: str, out_dir: str, interval: int = 10) -> int:
    """每隔 interval 帧保存一张图片，返回保存的图片数量。"""
    if cv2 is None:
        raise RuntimeError("缺少依赖 opencv-python，请先运行: pip install opencv-python")

    os.makedirs(out_dir, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"[跳过] 无法打开视频: {video_path}")
        return 0

    frame_idx = 0
    save_id = 0
    base_name = os.path.splitext(os.path.basename(video_path))[0]

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % interval == 0:
            name = f"{base_name}_frame_{save_id:06d}.jpg"
            cv2.imwrite(os.path.join(out_dir, name), frame)
            save_id += 1
        frame_idx += 1

    cap.release()
    print(f"[完成] {os.path.basename(video_path)} -> 保存 {save_id} 张")
    return save_id


def main() -> None:
    parser = argparse.ArgumentParser(description="从原始视频抽帧")
    parser.add_argument("--video", help="单个视频路径；不传则处理 data/raw 下全部视频")
    parser.add_argument("--raw-dir", default=DEFAULT_RAW_DIR, help="原始视频目录")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="抽帧输出目录")
    parser.add_argument("--interval", type=int, default=10, help="每隔多少帧取一张")
    args = parser.parse_args()

    videos = []
    if args.video:
        videos = [args.video]
    else:
        for ext in ("*.mp4", "*.avi", "*.mov", "*.mkv"):
            videos.extend(glob.glob(os.path.join(args.raw_dir, ext)))

    if not videos:
        print("[提示] 未找到视频文件，请把视频放到 data/raw 后再运行。")
        return

    total = 0
    for v in sorted(videos):
        total += extract_frames(v, args.out_dir, args.interval)
    print(f"[全部完成] 共保存 {total} 张帧到 {args.out_dir}")


if __name__ == "__main__":
    main()
