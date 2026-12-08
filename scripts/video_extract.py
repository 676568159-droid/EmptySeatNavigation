"""视频抽帧脚本（成员4 / 数据工程）。

从 data/raw 下的原始视频按固定间隔抽帧，输出到 data/datasets/frames，
供后续人工标注与数据集划分使用。

可靠性说明：
- 每张图片写入后都会校验落盘且非空，写入失败立即报错；
- 使用 imencode + 二进制写文件，兼容 Windows 中文 / 非 ASCII 路径；
- 有任何视频打不开、帧写入失败或抽帧数为 0 时，进程以非零退出码结束。

用法：
    python scripts/video_extract.py
    python scripts/video_extract.py --interval 10 --video data/raw/canteen.mp4
"""

import argparse
import glob
import os
import sys

try:
    import cv2
except ImportError:
    cv2 = None

# 以仓库根目录为基准，脚本位于 scripts/ 下
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RAW_DIR = os.path.join(BASE_DIR, "data", "raw")
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "data", "datasets", "frames")


def _write_image(path: str, frame) -> bool:
    """编码后以二进制落盘，兼容中文路径；返回是否写入成功。"""
    ok, buf = cv2.imencode(".jpg", frame)
    if not ok:
        print(f"[编码失败] {path}")
        return False
    try:
        with open(path, "wb") as f:
            f.write(buf.tobytes())
    except OSError as e:
        print(f"[写入失败] {path}: {e}")
        return False
    # 校验文件确实存在且非空，避免“显示成功但实际 0 文件”
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        print(f"[写入失败] 文件缺失或为空: {path}")
        return False
    return True


def extract_frames(video_path: str, out_dir: str, interval: int = 10):
    """每隔 interval 帧保存一张图片，返回 (成功帧数, 失败帧数)。"""
    if cv2 is None:
        raise RuntimeError("缺少依赖 opencv-python，请先运行: pip install opencv-python")

    if not os.path.isfile(video_path):
        print(f"[错误] 视频不存在: {video_path}")
        return 0, 1

    os.makedirs(out_dir, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"[错误] 无法打开视频: {video_path}")
        return 0, 1

    frame_idx = 0
    save_id = 0
    failed = 0
    base_name = os.path.splitext(os.path.basename(video_path))[0]

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % interval == 0:
            name = f"{base_name}_frame_{save_id:06d}.jpg"
            if _write_image(os.path.join(out_dir, name), frame):
                save_id += 1
            else:
                failed += 1
        frame_idx += 1

    cap.release()

    if save_id == 0 and failed == 0:
        print(f"[错误] 未从视频读出任何帧: {video_path}")
        return 0, 1

    print(f"[完成] {os.path.basename(video_path)} -> 保存 {save_id} 张, 失败 {failed} 张")
    return save_id, failed


def main() -> int:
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
        print("[错误] 未找到视频文件，请把视频放到 data/raw 后再运行。")
        return 1

    total_saved = 0
    total_failed = 0
    for v in sorted(videos):
        saved, failed = extract_frames(v, args.out_dir, args.interval)
        total_saved += saved
        total_failed += failed

    if total_failed > 0 or total_saved == 0:
        print(f"[失败] 共保存 {total_saved} 张, 失败 {total_failed} 张，退出码 1。")
        return 1

    print(f"[全部完成] 共保存 {total_saved} 张帧到 {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
