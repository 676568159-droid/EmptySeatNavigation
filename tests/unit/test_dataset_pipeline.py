"""数据流水线回归测试（成员4 / 数据工程）。

覆盖：
- 划分退出码、train/val/test 无交集、图文成对；
- 缺失标注非零退出，不伪造空标注；
- 输出目录非空默认拒绝；
- 增强后 train 扩容、val/test 原样复制，源数据不被改动；
- 缺 split 目录 / 缺标注非零退出；
- 源与输出路径重叠（相同、上下级）拒绝，且不删除输入；
- --force 重建清除残留旧样本；
- 水平翻转标注 x_center 换算。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.split_dataset import main as split_main  # noqa: E402
from scripts.augment import main as augment_main, _flip_label  # noqa: E402

IMG_EXTS = (".jpg", ".jpeg", ".png")
LABEL = "0 0.5 0.5 0.1 0.2"


def _make_image(path: Path, color: tuple = (120, 120, 120)) -> None:
    Image.new("RGB", (64, 64), color).save(path)


def _make_flat(src_root: Path, count: int, missing_label: int | None = None) -> None:
    frames = src_root / "frames"
    ann = src_root / "annotations"
    frames.mkdir(parents=True, exist_ok=True)
    ann.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        _make_image(frames / f"img_{i:03d}.jpg")
        if missing_label != i:
            (ann / f"img_{i:03d}.txt").write_text(LABEL + "\n", encoding="utf-8")


def _make_v1(root: Path, counts: dict[str, int] | None = None) -> None:
    counts = counts or {"train": 4, "val": 2, "test": 1}
    for split, n in counts.items():
        img_dir = root / split / "images"
        lab_dir = root / split / "labels"
        img_dir.mkdir(parents=True, exist_ok=True)
        lab_dir.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            base = f"{split}_{i:03d}"
            _make_image(img_dir / f"{base}.jpg")
            (lab_dir / f"{base}.txt").write_text(LABEL + "\n", encoding="utf-8")


def _images(root: Path, split: str) -> list[str]:
    d = root / split / "images"
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if p.suffix.lower() in IMG_EXTS)


def _labels(root: Path, split: str) -> list[str]:
    d = root / split / "labels"
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir())


def _run(argv: list[str], main) -> int:
    old = sys.argv
    sys.argv = argv
    try:
        return main()
    finally:
        sys.argv = old


# ---------- split_dataset ----------


def test_split_basic_no_overlap(tmp_path: Path) -> None:
    src = tmp_path / "src"
    v1 = tmp_path / "v1"
    _make_flat(src, 10)

    rc = _run([
        "split_dataset.py",
        "--img-dir", str(src / "frames"),
        "--label-dir", str(src / "annotations"),
        "--dst-root", str(v1),
        "--train", "0.7", "--val", "0.2", "--seed", "42",
    ], split_main)
    assert rc == 0

    sets = {s: set(_images(v1, s)) for s in ("train", "val", "test")}
    assert sets["train"].isdisjoint(sets["val"])
    assert sets["train"].isdisjoint(sets["test"])
    assert sets["val"].isdisjoint(sets["test"])
    assert len(set().union(*sets.values())) == 10

    for s in sets:
        for img in sets[s]:
            base = os.path.splitext(img)[0]
            assert (v1 / s / "labels" / f"{base}.txt").exists()


def test_split_missing_label_fails_and_no_empty_txt(tmp_path: Path) -> None:
    src = tmp_path / "src"
    v1 = tmp_path / "v1"
    _make_flat(src, 5, missing_label=3)

    rc = _run([
        "split_dataset.py",
        "--img-dir", str(src / "frames"),
        "--label-dir", str(src / "annotations"),
        "--dst-root", str(v1),
    ], split_main)
    assert rc == 1
    # 缺失标注不会被伪造成空文件
    assert not (src / "annotations" / "img_003.txt").exists()


def test_split_refuses_nonempty_without_force(tmp_path: Path) -> None:
    src = tmp_path / "src"
    v1 = tmp_path / "v1"
    _make_flat(src, 5)
    base = [
        "split_dataset.py",
        "--img-dir", str(src / "frames"),
        "--label-dir", str(src / "annotations"),
        "--dst-root", str(v1),
    ]
    assert _run(base, split_main) == 0
    # 第二次重复划分、不加 --force 应拒绝
    assert _run(base, split_main) == 1


def test_split_rejects_overlapping_paths(tmp_path: Path) -> None:
    frames = tmp_path / "frames"
    ann = tmp_path / "ann"
    frames.mkdir()
    ann.mkdir()
    _make_image(frames / "a.jpg")
    (ann / "a.txt").write_text(LABEL + "\n")
    # 输出目录指向图片目录本身，重叠应被拒绝
    rc = _run([
        "split_dataset.py",
        "--img-dir", str(frames),
        "--label-dir", str(ann),
        "--dst-root", str(frames),
        "--force",
    ], split_main)
    assert rc == 1
    assert (frames / "a.jpg").exists()


@pytest.mark.parametrize("train,val", [
    ("-0.2", "0.2"),   # train 为负
    ("0.2", "-0.1"),   # val 为负
    ("0.8", "0.3"),    # train+val >= 1
    ("nan", "0.2"),    # 非有限值 NaN
    ("0.2", "inf"),    # 非有限值无穷大
])
def test_split_rejects_invalid_ratios(tmp_path: Path, train: str, val: str) -> None:
    src = tmp_path / "src"
    v1 = tmp_path / "v1"
    _make_flat(src, 5)

    rc = _run([
        "split_dataset.py",
        "--img-dir", str(src / "frames"),
        "--label-dir", str(src / "annotations"),
        "--dst-root", str(v1),
        "--train", train,
        "--val", val,
    ], split_main)
    assert rc == 1
    # 非法比例不应产出任何划分结果
    assert not v1.exists() or not any(v1.iterdir())


# ---------- augment ----------


def test_augment_full_pipeline(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _make_v1(v1, {"train": 4, "val": 2, "test": 1})

    rc = _run([
        "augment.py", "--src-root", str(v1), "--dst-root", str(v2),
    ], augment_main)
    assert rc == 0

    # train 每张 4 个变体，图文成对
    assert len(_images(v2, "train")) == 16
    assert len(_labels(v2, "train")) == 16
    # val/test 原样复制
    assert len(_images(v2, "val")) == 2
    assert len(_labels(v2, "val")) == 2
    assert len(_images(v2, "test")) == 1
    assert len(_labels(v2, "test")) == 1
    # 源数据集未被改动
    assert len(list((v1 / "train" / "images").iterdir())) == 4


def test_augment_missing_val_label_fails(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _make_v1(v1)
    next((v1 / "val" / "labels").iterdir()).unlink()

    rc = _run([
        "augment.py", "--src-root", str(v1), "--dst-root", str(v2),
    ], augment_main)
    assert rc == 1


def test_augment_missing_split_dir_fails(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _make_v1(v1)
    shutil.rmtree(v1 / "val")

    rc = _run([
        "augment.py", "--src-root", str(v1), "--dst-root", str(v2),
    ], augment_main)
    assert rc == 1


def test_augment_rejects_overlapping_src_dst(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    _make_v1(v1)
    before = len(list((v1 / "train" / "images").iterdir()))

    rc = _run([
        "augment.py", "--src-root", str(v1), "--dst-root", str(v1), "--force",
    ], augment_main)
    assert rc == 1
    # 拒绝后源文件一张都不能少
    after = len(list((v1 / "train" / "images").iterdir()))
    assert before == after


def test_augment_dst_parent_of_src_rejected(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    _make_v1(v1)
    # 输出目录是源目录的上级，属于危险重叠
    rc = _run([
        "augment.py", "--src-root", str(v1), "--dst-root", str(tmp_path),
    ], augment_main)
    assert rc == 1


def test_augment_force_removes_stale_files(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _make_v1(v1)
    base = ["augment.py", "--src-root", str(v1), "--dst-root", str(v2)]
    assert _run(base, augment_main) == 0

    stale = v2 / "train" / "images" / "stale_orig.jpg"
    stale.write_text("stale", encoding="utf-8")

    # 不加 --force：非空目录拒绝，旧文件保留
    assert _run(base, augment_main) == 1
    assert stale.exists()
    # 加 --force：重建后旧样本清除
    assert _run(base + ["--force"], augment_main) == 0
    assert not stale.exists()


def test_flip_label_x_center(tmp_path: Path) -> None:
    src = tmp_path / "a.txt"
    dst = tmp_path / "a_flip.txt"
    src.write_text(
        "0 0.300000 0.5 0.1 0.2\n0 0.800000 0.4 0.09 0.18\n",
        encoding="utf-8",
    )
    _flip_label(src, dst)
    lines = dst.read_text().splitlines()
    assert lines[0].split()[1] == "0.700000"
    assert lines[1].split()[1] == "0.200000"
