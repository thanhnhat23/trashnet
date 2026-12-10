r"""Prepare OV2640 domain-adaptation datasets for YOLO11n 2-stage fine-tuning.

Implements Bước 1.3 + Phase 2.1 + Phase 2.3 from PLAN_OV2640_DOMAIN.md:
  1. Stratified block-split of reviewed OV2640 images -> train_real (70%) / val_real (30%).
  2. Degradation-aware augmentation (reusing ml/degrade.py + white-tray highlight compression)
     for 50% of a balanced subset of data/detect/train (all human m_* + stratified p2_*).
  3. Generates data_stage1.yaml and data_stage2.yaml with train_real oversampling via .txt lists.

Usage:
    .\server\.venv\Scripts\python.exe ml\degrade_detect.py
"""
from __future__ import annotations

import argparse
import shutil
import zlib
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from common import ROOT, read_image, write_jpeg
from degrade import degrade

CLASSES = ["Battery", "Bio", "Glass", "Mask", "Metal", "Paper", "Plastic"]
IMG_EXTS = {".jpg", ".jpeg", ".png"}


def apply_highlight_compression(img: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Simulate white-tray flash overexposure (gamma < 0.8 + bright lift)."""
    out = img.astype(np.float32)
    gamma = float(rng.uniform(0.60, 0.80))
    offset = float(rng.uniform(10.0, 25.0))
    out = 255.0 * np.power(np.clip(out, 0, 255) / 255.0, gamma) + offset
    return np.clip(out, 0, 255).astype(np.uint8)


def degrade_ov2640(img: np.ndarray, level: int, rng: np.random.Generator) -> np.ndarray:
    """OV2640 degradation + 25% probability white-tray highlight compression."""
    out = degrade(img, level, rng)
    if rng.random() < 0.25:
        out = apply_highlight_compression(out, rng)
    return out


def primary_class(label_path: Path) -> int:
    if not label_path.exists():
        return -1
    for line in label_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if parts:
            return int(parts[0])
    return -1


def split_real_dataset(autolabel_dir: Path, out_root: Path, val_ratio: float = 0.30) -> tuple[list[Path], list[Path]]:
    """Deterministic contiguous block split per class to prevent frame leakage."""
    src_img = autolabel_dir / "images"
    src_lbl = autolabel_dir / "labels"

    train_img = out_root / "train_real" / "images"
    train_lbl = out_root / "train_real" / "labels"
    val_img = out_root / "val_real" / "images"
    val_lbl = out_root / "val_real" / "labels"

    for d in (train_img, train_lbl, val_img, val_lbl):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    by_cls: dict[int, list[Path]] = defaultdict(list)
    for p in sorted(src_img.iterdir()):
        if p.is_file() and p.suffix.lower() in IMG_EXTS:
            cid = primary_class(src_lbl / f"{p.stem}.txt")
            if cid >= 0:
                by_cls[cid].append(p)

    train_paths: list[Path] = []
    val_paths: list[Path] = []

    print("=== Bước 1.3: Tách train_real / val_real (70/30 block split) ===")
    for cid in sorted(by_cls):
        items = by_cls[cid]
        n = len(items)
        n_val = max(1, round(n * val_ratio)) if n >= 3 else 0
        n_train = n - n_val
        # Contiguous tail block -> val_real (avoids consecutive frame leakage)
        tr_items = items[:n_train]
        va_items = items[n_train:]
        for src in tr_items:
            dst_i = train_img / src.name
            shutil.copy2(src, dst_i)
            shutil.copy2(src_lbl / f"{src.stem}.txt", train_lbl / f"{src.stem}.txt")
            train_paths.append(dst_i)
        for src in va_items:
            dst_i = val_img / src.name
            shutil.copy2(src, dst_i)
            shutil.copy2(src_lbl / f"{src.stem}.txt", val_lbl / f"{src.stem}.txt")
            val_paths.append(dst_i)
        print(f"  {CLASSES[cid]:8s}: total={n:3d} -> train_real={len(tr_items):3d}, val_real={len(va_items):3d}")

    print(f"Total: train_real={len(train_paths)}, val_real={len(val_paths)}")
    return train_paths, val_paths


def build_degraded_and_yamls(
    detect_train: Path,
    out_root: Path,
    train_real: list[Path],
    val_real: list[Path],
    max_p2: int = 1250,
    seed: int = 42,
) -> None:
    """Build 50% clean + 50% OV2640-degraded general pool and Stage 1 / Stage 2 YAMLs."""
    rng = np.random.default_rng(seed)
    src_img_dir = detect_train / "images"
    src_lbl_dir = detect_train / "labels"

    deg_img_dir = out_root / "degraded" / "images"
    deg_lbl_dir = out_root / "degraded" / "labels"
    deg_img_dir.mkdir(parents=True, exist_ok=True)
    deg_lbl_dir.mkdir(parents=True, exist_ok=True)

    # 1. Gather all human-labeled m_* + stratified sample of p2_* (fast early-stop sampling)
    m_files: list[Path] = []
    p2_all: list[Path] = []
    for p in sorted(src_img_dir.iterdir()):
        if not (p.is_file() and p.suffix.lower() in IMG_EXTS):
            continue
        if p.name.startswith("m_"):
            m_files.append(p)
        else:
            p2_all.append(p)

    rng.shuffle(p2_all)
    per_cls = max(1, max_p2 // len(CLASSES))
    p2_by_cls: dict[int, list[Path]] = defaultdict(list)
    for p in p2_all:
        cid = primary_class(src_lbl_dir / f"{p.stem}.txt")
        if cid >= 0 and len(p2_by_cls[cid]) < per_cls:
            p2_by_cls[cid].append(p)
            if len(p2_by_cls) == len(CLASSES) and all(len(v) >= per_cls for v in p2_by_cls.values()):
                break

    p2_selected = [p for cid in sorted(p2_by_cls) for p in p2_by_cls[cid]]

    general_pool = m_files + p2_selected
    print(f"\n=== Phase 2.1: General pool ({len(m_files)} m_* + {len(p2_selected)} p2_* = {len(general_pool)} images) ===")

    # 2. Apply 50% clean / 50% degraded (L1: 50%, L2: 35%, L3: 15%)
    stage1_general: list[Path] = []
    stage2_replay: list[Path] = []
    deg_by_cls: dict[int, list[Path]] = defaultdict(list)
    lvl_counts = {1: 0, 2: 0, 3: 0}
    generated = 0

    for src in general_pool:
        src_lbl = src_lbl_dir / f"{src.stem}.txt"
        if not src_lbl.exists():
            continue
        item_rng = np.random.default_rng(zlib.crc32(f"{src.name}:{seed}".encode()))
        if item_rng.random() < 0.50:
            r = item_rng.random()
            lvl = 1 if r < 0.50 else (2 if r < 0.85 else 3)
            lvl_counts[lvl] += 1
            dst_i = deg_img_dir / f"{src.stem}_ovd{lvl}.jpg"
            dst_l = deg_lbl_dir / f"{src.stem}_ovd{lvl}.txt"
            if not dst_i.exists() or not dst_l.exists():
                img = read_image(src)
                if img is None:
                    continue
                deg = degrade_ov2640(img, lvl, item_rng)
                write_jpeg(dst_i, deg, quality=92)
                shutil.copy2(src_lbl, dst_l)
                generated += 1
            stage1_general.append(dst_i)
            if lvl <= 2:
                cid = primary_class(dst_l)
                if cid >= 0:
                    deg_by_cls[cid].append(dst_i)
        else:
            stage1_general.append(src)

    # Balanced replay of ~350 degraded L1-L2 images (50/class across all 7 classes, protects Bio & Glass in Stage 2!)
    for cid in sorted(deg_by_cls):
        pool = deg_by_cls[cid]
        k = min(55, len(pool))
        idxs = rng.choice(len(pool), size=k, replace=False) if len(pool) > k else range(len(pool))
        stage2_replay.extend(pool[i] for i in idxs)

    print(f"Degraded generated: {generated} new (L1={lvl_counts[1]}, L2={lvl_counts[2]}, L3={lvl_counts[3]})")

    # 3. Write .txt lists and YAMLs
    stage1_list = stage1_general + train_real * 4
    stage2_list = train_real * 6 + stage2_replay

    s1_txt = out_root / "stage1_train.txt"
    s2_txt = out_root / "stage2_train.txt"
    val_txt = out_root / "val_real.txt"

    s1_txt.write_text("\n".join(str(p.resolve()) for p in stage1_list) + "\n", encoding="utf-8")
    s2_txt.write_text("\n".join(str(p.resolve()) for p in stage2_list) + "\n", encoding="utf-8")
    val_txt.write_text("\n".join(str(p.resolve()) for p in val_real) + "\n", encoding="utf-8")

    names_block = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    (out_root / "data_stage1.yaml").write_text(
        f"train: {s1_txt.resolve().as_posix()}\n"
        f"val: {val_txt.resolve().as_posix()}\n"
        f"names:\n{names_block}\n",
        encoding="utf-8",
    )
    (out_root / "data_stage2.yaml").write_text(
        f"train: {s2_txt.resolve().as_posix()}\n"
        f"val: {val_txt.resolve().as_posix()}\n"
        f"names:\n{names_block}\n",
        encoding="utf-8",
    )
    print(f"Stage 1 train list: {len(stage1_list)} entries ({len(stage1_general)} general + {len(train_real)*4} real x4)")
    print(f"Stage 2 train list: {len(stage2_list)} entries ({len(train_real)*6} real x6 + {len(stage2_replay)} replay L1-L2)")
    print(f"Val real list:      {len(val_real)} entries")
    print(f"Wrote {out_root / 'data_stage1.yaml'} and {out_root / 'data_stage2.yaml'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--autolabel", type=Path, default=ROOT / "data" / "detect_ov2640" / "autolabel")
    ap.add_argument("--detect-train", type=Path, default=ROOT / "data" / "detect" / "train")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "detect_ov2640")
    ap.add_argument("--val-ratio", type=float, default=0.30)
    ap.add_argument("--max-p2", type=int, default=1250)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    train_real, val_real = split_real_dataset(a.autolabel, a.out, a.val_ratio)
    build_degraded_and_yamls(a.detect_train, a.out, train_real, val_real, a.max_p2, a.seed)


if __name__ == "__main__":
    main()
