r"""Prepare OV2640 domain-adaptation datasets with anti-overfitting & anti-forgetting safeguards.

Key anti-overfitting design:
  1. Reads reviewed OV2640 samples from data/dataset/labeled/.
  2. Uses strided 4-frame group blocks (3 train : 1 val) so all sessions/angles appear in both splits
     without adjacent-frame leakage.
  3. Retains a large, balanced 6-class general pool (up to 4,200 images from base/train, 30% degraded)
     and caps real-image oversampling at x2 (never x6) so the model cannot memorize white-tray backgrounds
     or forget items already in the original dataset.
  4. Validates checkpoint selection on `val_mixed` (unique `val_real` + `base/val`) so `best.pt`
     must perform well on BOTH real OV2640 images AND all 6 original dataset classes.

Usage:
    .\server\.venv\Scripts\python.exe ml\degrade_detect.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zlib
from collections import defaultdict
from pathlib import Path

import numpy as np

from common import ROOT, read_image, write_jpeg
from degrade import degrade
from detect_classes import CLASSES

IMG_EXTS = {".jpg", ".jpeg", ".png"}


def apply_highlight_compression(img: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Simulate white-tray overexposure (gamma < 0.8 + bright lift)."""
    out = img.astype(np.float32)
    gamma = float(rng.uniform(0.62, 0.82))
    offset = float(rng.uniform(8.0, 22.0))
    out = 255.0 * np.power(np.clip(out, 0, 255) / 255.0, gamma) + offset
    return np.clip(out, 0, 255).astype(np.uint8)


def degrade_ov2640(img: np.ndarray, level: int, rng: np.random.Generator) -> np.ndarray:
    out = degrade(img, level, rng)
    if rng.random() < 0.25:
        out = apply_highlight_compression(out, rng)
    return out


def primary_class(label_path: Path) -> int:
    if not label_path.exists():
        return -1
    first = -1
    for line in label_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if parts:
            cid = int(parts[0])
            if not 0 <= cid < len(CLASSES):
                raise ValueError(f"{label_path}: invalid class ID {cid}")
            if first == -1:
                first = cid
    return first


def unique_images(paths, seen: set[bytes]) -> list[Path]:
    """Keep the first instance even when another copy has a different filename."""
    result = []
    for path in paths:
        digest = hashlib.sha256(path.read_bytes()).digest()
        if digest not in seen:
            seen.add(digest)
            result.append(path)
    return result


def split_real_dataset(sources: list[Path], out_root: Path, group_size: int = 4) -> tuple[list[Path], list[Path]]:
    """Merge autolabel + collected sources and perform strided group-block split (75% train / 25% val)."""
    train_img = out_root / "train_real" / "images"
    train_lbl = out_root / "train_real" / "labels"
    val_img = out_root / "val_real" / "images"
    val_lbl = out_root / "val_real" / "labels"

    for d in (train_img, train_lbl, val_img, val_lbl):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    by_cls: dict[int, list[tuple[Path, Path]]] = defaultdict(list)
    seen_stems: set[str] = set()

    for src_root in sources:
        img_dir = src_root / "images"
        lbl_dir = src_root / "labels"
        if not img_dir.exists() or not lbl_dir.exists():
            continue
        for p in sorted(img_dir.iterdir()):
            if not (p.is_file() and p.suffix.lower() in IMG_EXTS):
                continue
            lp = lbl_dir / f"{p.stem}.txt"
            cid = primary_class(lp)
            if cid >= 0 and p.stem not in seen_stems:
                seen_stems.add(p.stem)
                by_cls[cid].append((p, lp))

    train_paths: list[Path] = []
    val_paths: list[Path] = []
    seen_images: set[bytes] = set()

    print("=== Bước 1.3: Tách train_real / val_real (strided group split 75/25 chống học vẹt & rò rỉ frame) ===")
    for cid in sorted(by_cls):
        items = by_cls[cid]
        tr_items, va_items = [], []
        # Group consecutive frames in blocks of `group_size`: every 4th block goes to val_real
        blocks = [items[i : i + group_size] for i in range(0, len(items), group_size)]
        if len(blocks) == 1 and len(items) >= 4:
            cut = max(1, len(items) // 4)
            tr_items, va_items = items[:-cut], items[-cut:]
        else:
            for bi, blk in enumerate(blocks):
                if bi % 4 == 3:
                    va_items.extend(blk)
                else:
                    tr_items.extend(blk)
            if not va_items and len(tr_items) >= 4:
                va_items.append(tr_items.pop())

        # Deduplicate after grouping so later frames stay in their original split.
        labels = dict(items)
        tr_items = unique_images((p for p, _ in tr_items), seen_images)
        va_items = unique_images((p for p, _ in va_items), seen_images)
        for src_i in tr_items:
            src_l = labels[src_i]
            dst_i = train_img / src_i.name
            shutil.copy2(src_i, dst_i)
            shutil.copy2(src_l, train_lbl / src_l.name)
            train_paths.append(dst_i)
        for src_i in va_items:
            src_l = labels[src_i]
            dst_i = val_img / src_i.name
            shutil.copy2(src_i, dst_i)
            shutil.copy2(src_l, val_lbl / src_l.name)
            val_paths.append(dst_i)
        print(f"  {CLASSES[cid]:8s}: total={len(items):3d} -> train_real={len(tr_items):3d}, val_real={len(va_items):3d}")

    print(f"Total real OV2640: train_real={len(train_paths)}, val_real={len(val_paths)}")
    return train_paths, val_paths


def build_degraded_and_yamls(
    detect_root: Path,
    out_root: Path,
    train_real: list[Path],
    val_real: list[Path],
    max_p2: int = 4200,
    deg_prob: float = 0.30,
    seed: int = 42,
    required: frozenset[str] = frozenset(),
) -> None:
    """Build 6-class anti-forgetting pool directly from native 6-class base/ + Stage 1/2 YAMLs."""
    rng = np.random.default_rng(seed)
    src_img_dir = detect_root / "train" / "images"
    src_lbl_dir = detect_root / "train" / "labels"
    clean_val_img_dir = detect_root / "val" / "images"

    deg_img_dir = out_root / "degraded6" / "images"
    deg_lbl_dir = out_root / "degraded6" / "labels"
    for d in (deg_img_dir, deg_lbl_dir):
        d.mkdir(parents=True, exist_ok=True)

    clean_val = (
        sorted(p for p in clean_val_img_dir.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS)
        if clean_val_img_dir.exists()
        else []
    )
    # Exclude validation copies before sampling or applying degradation.
    seen: set[bytes] = set()
    val_mixed = unique_images(val_real + clean_val, seen)
    train_real = unique_images(train_real, seen)
    candidates = sorted(p for p in src_img_dir.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS)
    m_files: list[Path] = []
    p2_all: list[Path] = []
    for p in unique_images(candidates, seen):
        if p.name.startswith("m_"):
            m_files.append(p)
        else:
            p2_all.append(p)

    rng.shuffle(p2_all)
    # Stable priority within the shuffled pool. Never bypass validation deduplication.
    p2_all.sort(key=lambda p: p.name not in required)
    # Balance across all 6 classes in base/train
    per_cls = max(1, max_p2 // len(CLASSES))
    p2_by_cls: dict[int, list[Path]] = defaultdict(list)
    for p in p2_all:
        cid = primary_class(src_lbl_dir / f"{p.stem}.txt")
        if 0 <= cid < len(CLASSES) and (len(p2_by_cls[cid]) < per_cls or p.name in required):
            p2_by_cls[cid].append(p)

    p2_selected = [p for cid in sorted(p2_by_cls) for p in p2_by_cls[cid]]
    general_pool = m_files + p2_selected
    print(f"\n=== Phase 2: 6-class anti-forgetting pool (from native 6-class {detect_root.name}/) ===")

    stage1_general: list[Path] = []
    originals: dict[Path, str] = {}
    clean_by_cls: dict[int, list[Path]] = defaultdict(list)
    deg_by_cls: dict[int, list[Path]] = defaultdict(list)
    generated = 0

    for src in general_pool:
        src_lbl = src_lbl_dir / f"{src.stem}.txt"
        cid = primary_class(src_lbl)
        if not (0 <= cid < len(CLASSES)):
            continue
        item_rng = np.random.default_rng(zlib.crc32(f"{src.name}:{seed}".encode()))
        if item_rng.random() < deg_prob:
            r = item_rng.random()
            lvl = 1 if r < 0.55 else (2 if r < 0.90 else 3)
            if src.name in required:
                lvl = min(lvl, 2)  # Stage 2 excludes heavy degradation.
            dst_i = deg_img_dir / f"{src.stem}_ovd{lvl}.jpg"
            dst_l = deg_lbl_dir / f"{src.stem}_ovd{lvl}.txt"
            if not dst_i.exists():
                img = read_image(src)
                if img is None:
                    continue
                deg = degrade_ov2640(img, lvl, item_rng)
                write_jpeg(dst_i, deg, quality=92)
                generated += 1
            shutil.copy2(src_lbl, dst_l)  # labels can change even when the cached image is unchanged
            stage1_general.append(dst_i)
            if lvl <= 2:
                deg_by_cls[cid].append(dst_i)
        else:
            stage1_general.append(src)
            clean_by_cls[cid].append(src)
        originals[stage1_general[-1]] = src.name

    # Keep reviewed images even when they exceed the 200-image replay target.
    stage2_replay: list[Path] = []
    for cid in range(len(CLASSES)):
        pools = (clean_by_cls[cid], deg_by_cls[cid])
        pinned = [p for pool in pools for p in pool if originals[p] in required]
        stage2_replay.extend(pinned)
        remaining = max(0, 200 - len(pinned))
        for pool, target in zip(pools, (120, 80)):
            optional = [p for p in pool if originals[p] not in required]
            count = min(remaining, len(optional), max(0, target - (len(pool) - len(optional))))
            if count:
                idxs = rng.choice(len(optional), size=count, replace=False)
                stage2_replay.extend(optional[i] for i in idxs)
                remaining -= count

    stage1_list = stage1_general + train_real * 2
    stage2_list = stage2_replay + train_real * 2
    for stage, paths in enumerate((stage1_list, stage2_list), 1):
        missing = required - {originals.get(p, p.name) for p in paths}
        if missing:
            raise ValueError(f"Stage {stage}: missing required train images: {sorted(missing)}")
        print(f"Stage {stage}: {len(required)} reviewed train images included")

    s1_txt = out_root / "stage1_train.txt"
    s2_txt = out_root / "stage2_train.txt"
    val_real_txt = out_root / "val_real.txt"
    val_mixed_txt = out_root / "val_mixed.txt"

    s1_txt.write_text("\n".join(str(p.resolve()) for p in stage1_list) + "\n", encoding="utf-8")
    s2_txt.write_text("\n".join(str(p.resolve()) for p in stage2_list) + "\n", encoding="utf-8")
    val_real_txt.write_text("\n".join(str(p.resolve()) for p in val_real) + "\n", encoding="utf-8")
    val_mixed_txt.write_text("\n".join(str(p.resolve()) for p in val_mixed) + "\n", encoding="utf-8")

    names_block = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    for fname, tr_txt in (("data_stage1.yaml", s1_txt), ("data_stage2.yaml", s2_txt)):
        (out_root / fname).write_text(
            f"train: {tr_txt.resolve().as_posix()}\n"
            f"val: {val_mixed_txt.resolve().as_posix()}\n"
            f"names:\n{names_block}\n",
            encoding="utf-8",
        )

    print(f"New degraded images generated: {generated}")
    print(f"Stage 1 list: {len(stage1_list)} ({len(stage1_general)} general + {len(train_real)*2} real x2)")
    print(f"Stage 2 list: {len(stage2_list)} ({len(stage2_replay)} clean+deg replay + {len(train_real)*2} real x2)")
    print(f"Val mixed:    {len(val_mixed)} unique images from {len(val_real)} real + {len(clean_val)} original val")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labeled", type=Path, default=ROOT / "data" / "dataset" / "labeled")
    ap.add_argument("--base", type=Path, default=ROOT / "data" / "dataset" / "base")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "dataset")
    ap.add_argument("--max-p2", type=int, default=4200)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    from al_review import read_names
    if read_names(a.base / "data.yaml") != CLASSES or (a.labeled / "classes.txt").read_text("utf-8-sig").splitlines() != CLASSES:
        raise SystemExit("Class order must match shared/detect_classes.json in both base and labeled")
    required = frozenset()
    dataset = ROOT / "data" / "dataset"
    if a.base.resolve() == dataset / "base" and a.labeled.resolve() == dataset / "labeled":
        manifest = Path(__file__).with_name("reviewed_train.json")
        required = frozenset(json.loads(manifest.read_text("utf-8")))
        if len(required) != 224:
            raise ValueError("Expected 224 unique reviewed train images")
    train_real, val_real = split_real_dataset([a.labeled], a.out)
    build_degraded_and_yamls(a.base, a.out, train_real, val_real, a.max_p2, seed=a.seed, required=required)


if __name__ == "__main__":
    main()
