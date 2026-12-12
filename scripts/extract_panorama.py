"""全景视频稳定视角抽取脚本（成员4 / 数据工程）。

针对 360° 等距柱状投影（equirectangular，2:1）的全景视频：
固定一个朝向（yaw / pitch / 水平视场角），把环视畸变的全景画面重投影成
普通平面透视视角，消除上下与边缘的弯曲拉伸；再按固定间隔抽帧输出，供后续
人工标注与数据集划分使用。

可靠性说明：
- 每张图片写入后校验落盘且非空，写入失败立即计数；
- 使用 imencode + 二进制写文件，兼容 Windows 中文 / 非 ASCII 路径；
- 视频打不开、帧写入失败或抽帧数为 0 时，进程以非零退出码结束；
- 底部水印条带可通过 --bottom-crop 按比例裁掉，避免第三方标识进入训练集。

用法：
    python scripts/extract_panorama.py --video data/raw/canteen_pano.mp4
    python scripts/extract_panorama.py --yaw 30 --pitch -5 --fov 80 \
        --out-width 960 --out-height 540 --bottom-crop 0.12
"""

import argparse
import glob
import math
import os
import sys

import cv2
import numpy as np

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
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        print(f"[写入失败] 文件缺失或为空: {path}")
        return False
    return True


def build_perspective_map(pan_w: int, pan_h: int, out_w: int, out_h: int,
                          yaw_deg: float, pitch_deg: float,
                          fov_deg: float):
    """构建等距柱状全景到平面透视的重投影查找表。

    参数:
        pan_w, pan_h: 全景帧宽高（等距柱状投影）。
        out_w, out_h: 输出平面视角宽高。
        yaw_deg: 水平朝向角（度），绕竖直轴，0° 朝全景正前方。
        pitch_deg: 俯仰角（度），绕水平轴，抬头为正。
        fov_deg: 水平视场角（度）。

    返回:
        (map_x, map_y)：float32 查找表，形状 (out_h, out_w)，可直接
        传给 cv2.remap 做全景采样。
    """
    if min(pan_w, pan_h, out_w, out_h) <= 0:
        raise ValueError("宽高必须为正数")
    if not (0 < fov_deg < 180):
        raise ValueError("水平视场角需在 0~180 度之间")

    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    fov = math.radians(fov_deg)

    focal = (out_w / 2.0) / math.tan(fov / 2.0)

    u, v = np.meshgrid(np.arange(out_w, dtype=np.float64),
                       np.arange(out_h, dtype=np.float64))
    # 相机坐标系：z 朝前、x 朝右、y 朝上
    x = (u - out_w / 2.0) / focal
    y = -(v - out_h / 2.0) / focal
    z = np.ones_like(x)

    # 先俯仰（绕 x 轴），再偏航（绕 y 轴）。
    # 俯仰约定：抬头为正（pitch>0 看向全景上部）。相机光轴 (0,0,1)
    # 抬头后世界 y 分量应为 +sin(pitch)，因此采用 Rx(-pitch) 旋转：
    #   y' = y·cos + z·sin,  z' = -y·sin + z·cos
    cos_p, sin_p = math.cos(pitch), math.sin(pitch)
    y1 = y * cos_p + z * sin_p
    z1 = -y * sin_p + z * cos_p
    cos_y, sin_y = math.cos(yaw), math.sin(yaw)
    x2 = x * cos_y + z1 * sin_y
    z2 = -x * sin_y + z1 * cos_y

    # 世界方向 -> 经纬度
    lon = np.arctan2(x2, z2)
    norm = np.sqrt(x2 * x2 + y1 * y1 + z2 * z2)
    lat = np.arcsin(np.clip(y1 / norm, -1.0, 1.0))

    map_x = ((lon / (2.0 * math.pi)) + 0.5) * pan_w
    map_y = (0.5 - lat / math.pi) * pan_h
    return map_x.astype(np.float32), map_y.astype(np.float32)


def project_perspective(frame: np.ndarray, map_x: np.ndarray, map_y: np.ndarray,
                        bottom_crop: float = 0.0) -> np.ndarray:
    """对单帧做全景重投影，并按需裁掉底部水印条带。

    参数:
        frame: 全景 BGR 帧。
        map_x, map_y: build_perspective_map 生成的查找表。
        bottom_crop: 底部裁掉高度比例（0~1），用于去除底部水印；0 表示不裁。
    """
    if not 0.0 <= bottom_crop < 1.0:
        raise ValueError("bottom_crop 需在 [0, 1) 之间")
    projected = cv2.remap(frame, map_x, map_y, cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_WRAP)
    if bottom_crop > 0:
        keep_h = int(round(projected.shape[0] * (1.0 - bottom_crop)))
        projected = projected[:keep_h, :]
    return projected


def extract_panorama(video_path: str, out_dir: str, interval: int = 10,
                     yaw: float = 0.0, pitch: float = 0.0, fov: float = 90.0,
                     out_w: int = 960, out_h: int = 540,
                     bottom_crop: float = 0.0):
    """按固定朝向与间隔从全景视频抽取平面视角帧，返回 (成功帧数, 失败帧数)。"""
    if interval <= 0:
        print("[错误] interval 必须为正整数")
        return 0, 1
    if not os.path.isfile(video_path):
        print(f"[错误] 视频不存在: {video_path}")
        return 0, 1

    os.makedirs(out_dir, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"[错误] 无法打开视频: {video_path}")
        return 0, 1

    pan_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    pan_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if pan_w <= 0 or pan_h <= 0:
        cap.release()
        print(f"[错误] 无法读取视频尺寸: {video_path}")
        return 0, 1

    map_x, map_y = build_perspective_map(pan_w, pan_h, out_w, out_h,
                                         yaw, pitch, fov)

    frame_idx = 0
    save_id = 0
    failed = 0
    base_name = os.path.splitext(os.path.basename(video_path))[0]

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % interval == 0:
            view = project_perspective(frame, map_x, map_y, bottom_crop)
            name = f"{base_name}_pano_{save_id:06d}.jpg"
            if _write_image(os.path.join(out_dir, name), view):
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
    parser = argparse.ArgumentParser(description="从全景视频抽取固定朝向的平面视角帧")
    parser.add_argument("--video", help="单个全景视频路径；不传则处理 data/raw 下全部视频")
    parser.add_argument("--raw-dir", default=DEFAULT_RAW_DIR, help="原始视频目录")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="抽帧输出目录")
    parser.add_argument("--interval", type=int, default=10, help="每隔多少帧取一张")
    parser.add_argument("--yaw", type=float, default=0.0, help="水平朝向角（度）")
    parser.add_argument("--pitch", type=float, default=0.0, help="俯仰角（度）")
    parser.add_argument("--fov", type=float, default=90.0, help="水平视场角（度）")
    parser.add_argument("--out-width", type=int, default=960, help="输出视角宽度")
    parser.add_argument("--out-height", type=int, default=540, help="输出视角高度")
    parser.add_argument("--bottom-crop", type=float, default=0.0,
                        help="底部裁掉高度比例（0~1），用于去除水印")
    args = parser.parse_args()

    videos = []
    if args.video:
        videos = [args.video]
    else:
        for ext in ("*.mp4", "*.avi", "*.mov", "*.mkv"):
            videos.extend(glob.glob(os.path.join(args.raw_dir, ext)))

    if not videos:
        print("[错误] 未找到视频文件，请把全景视频放到 data/raw 后再运行。")
        return 1

    total_saved = 0
    total_failed = 0
    for v in sorted(videos):
        saved, failed = extract_panorama(
            v, args.out_dir, args.interval,
            args.yaw, args.pitch, args.fov,
            args.out_width, args.out_height, args.bottom_crop,
        )
        total_saved += saved
        total_failed += failed

    if total_failed > 0 or total_saved == 0:
        print(f"[失败] 共保存 {total_saved} 张, 失败 {total_failed} 张，退出码 1。")
        return 1

    print(f"[全部完成] 共保存 {total_saved} 张平面视角帧到 {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
