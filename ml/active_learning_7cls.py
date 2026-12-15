r"""Active Learning pipeline for the 7-class TrashNet original/ dataset.

Classes (0..6):
  0: Battery    -> Bin 2 (E-waste)
  1: Electronic -> Bin 2 (E-waste)
  2: Glass      -> Bin 3 (Other)
  3: Mask       -> Bin 3 (Other)
  4: Metal      -> Bin 3 (Other)
  5: Paper      -> Bin 1 (Paper)
  6: Plastic    -> Bin 4 (Plastic)

Stages:
  1: Convert hand-labeled X-AnyLabeling .json seeds + auto-label the 6 existing classes using server/models/trashnet-det.pt.
  2: Train Round-1 detector (RTX 3050 safe: SGD, batch=4, workers=0, plots=False) so the model learns Electronic (id=1).
  3: Auto-label remaining Electronic images using Round-1 best.pt + export low-conf/missed images to review_needed/.
  4: Rebuild data/dataset/base/ with clean stratified 85/15 train/val split and 7-class data.yaml.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
from collections import Counter
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ORIG_DIR = ROOT / "data" / "dataset" / "original"
WORK_DIR = ROOT / "data" / "dataset" / "al_work"
BASE_DIR = ROOT / "data" / "dataset" / "base"
INIT_WEIGHTS = ROOT / "server" / "models" / "trashnet-det.pt"
R1_RUN_DIR = ROOT / "ml" / "runs" / "al_round1"

CLASSES = ["Battery", "Electronic", "Glass", "Mask", "Metal", "Paper", "Plastic"]
NAME_TO_ID = {c.lower(): i for i, c in enumerate(CLASSES)}
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def parse_xany_json(jp: Path, fallback_cid: int) -> list[tuple[int, float, float, float, float]]:
    data = json.loads(jp.read_text(encoding="utf-8"))
    w = float(data.get("imageWidth") or 0)
    h = float(data.get("imageHeight") or 0)
    if w <= 0 or h <= 0:
        for ext in (".jpg", ".jpeg", ".png"):
            ip = jp.with_suffix(ext)
            if ip.exists():
                with Image.open(ip) as im:
                    w, h = im.size
                break
    if w <= 0 or h <= 0:
        return []
    out = []
    for sh in data.get("shapes", []):
        pts = sh.get("points") or []
        if len(pts) < 2:
            continue
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        x1, x2 = max(0.0, min(xs)), min(w, max(xs))
        y1, y2 = max(0.0, min(ys)), min(h, max(ys))
        bw, bh = (x2 - x1) / w, (y2 - y1) / h
        if bw < 0.01 or bh < 0.01:
            continue
        cx, cy = (x1 + x2) / 2.0 / w, (y1 + y2) / 2.0 / h
        cid = NAME_TO_ID.get(str(sh.get("label", "")).strip().lower(), fallback_cid)
        out.append((cid, clamp01(cx), clamp01(cy), clamp01(bw), clamp01(bh)))
    return out


def write_yolo_txt(path: Path, boxes: list[tuple[int, float, float, float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{c} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}" for c, cx, cy, bw, bh in boxes]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def write_xany_json(img_path: Path, dst_json: Path, boxes: list[tuple[int, float, float, float, float]]) -> None:
    with Image.open(img_path) as im:
        w, h = im.size
    shapes = []
    for cid, cx, cy, bw, bh in boxes:
        x1 = (cx - bw / 2.0) * w
        y1 = (cy - bh / 2.0) * h
        x2 = (cx + bw / 2.0) * w
        y2 = (cy + bh / 2.0) * h
        shapes.append({
            "label": CLASSES[cid],
            "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
            "group_id": None,
            "description": "",
            "difficult": False,
            "shape_type": "rectangle",
            "flags": {},
            "attributes": {},
        })
    payload = {
        "version": "4.3.3",
        "flags": {},
        "shapes": shapes,
        "imagePath": img_path.name,
        "imageData": None,
        "imageHeight": h,
        "imageWidth": w,
    }
    dst_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def load_meta() -> dict:
    mp = WORK_DIR / "meta.json"
    return json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}


def save_meta(meta: dict) -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    (WORK_DIR / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def list_class_images(cls_name: str) -> list[Path]:
    d = ORIG_DIR / cls_name.lower()
    if not d.exists():
        return []
    return sorted(
        Path(e.path) for e in os.scandir(d) if e.is_file() and Path(e.name).suffix.lower() in IMG_EXTS
    )


def stage1_seeds_and_existing6(device: str = "0", conf: float = 0.25) -> None:
    from ultralytics import YOLO

    print("=== STAGE 1: Parse hand-labeled seeds + auto-label 6 existing classes ===")
    lbl_root = WORK_DIR / "labels"
    meta = load_meta()

    # 1a. Parse all hand-labeled X-AnyLabeling .json files
    hand_counts = Counter()
    for cid, cname in enumerate(CLASSES):
        for ip in list_class_images(cname):
            jp = ip.with_suffix(".json")
            key = f"{cname.lower()}/{ip.name}"
            if jp.exists():
                boxes = parse_xany_json(jp, cid)
                if boxes:
                    write_yolo_txt(lbl_root / cname.lower() / f"{ip.stem}.txt", boxes)
                    meta[key] = {"source": "hand", "conf": 1.0, "n_boxes": len(boxes), "cls_id": cid}
                    hand_counts[cname] += 1
    print("Hand-labeled seeds loaded:", dict(hand_counts))

    # 1b. Auto-label unlabeled images of the 6 existing classes (skip Electronic = id 1)
    model = YOLO(str(INIT_WEIGHTS))
    for cid, cname in enumerate(CLASSES):
        if cid == 1:  # Electronic handled in Stage 3 after Round-1 training
            continue
        todo = [ip for ip in list_class_images(cname) if f"{cname.lower()}/{ip.name}" not in meta or meta[f"{cname.lower()}/{ip.name}"]["source"] != "hand"]
        if not todo:
            continue
        det_ok, det_low, missed = 0, 0, 0
        # Predict in batches of 32
        for i in range(0, len(todo), 32):
            batch = todo[i : i + 32]
            results = model.predict(
                [str(p) for p in batch],
                conf=conf,
                iou=0.50,
                imgsz=640,
                device=device,
                verbose=False,
            )
            for ip, r in zip(batch, results):
                key = f"{cname.lower()}/{ip.name}"
                boxes = []
                max_c = 0.0
                if r.boxes is not None and len(r.boxes) > 0:
                    xywhn = r.boxes.xywhn.cpu().numpy()
                    confs = r.boxes.conf.cpu().numpy()
                    order = confs.argsort()[::-1]
                    # Keep up to 3 highest-conf boxes (or all >= 0.35), forcing folder class ID
                    for idx in order[:3]:
                        cval = float(confs[idx])
                        if idx != order[0] and cval < 0.35:
                            continue
                        cx, cy, bw, bh = [clamp01(float(v)) for v in xywhn[idx]]
                        if bw >= 0.02 and bh >= 0.02:
                            boxes.append((cid, cx, cy, bw, bh))
                            max_c = max(max_c, cval)
                if boxes:
                    write_yolo_txt(lbl_root / cname.lower() / f"{ip.stem}.txt", boxes)
                    meta[key] = {"source": "auto_init", "conf": round(max_c, 4), "n_boxes": len(boxes), "cls_id": cid}
                    if max_c >= 0.45:
                        det_ok += 1
                    else:
                        det_low += 1
                else:
                    meta[key] = {"source": "missed", "conf": 0.0, "n_boxes": 0, "cls_id": cid}
                    missed += 1
        print(f"  {cname:10s}: total={len(todo):4d} | ok(>=0.45)={det_ok:4d} | low(<0.45)={det_low:3d} | missed={missed:3d}")

    save_meta(meta)
    print("Stage 1 complete!")


def stage2_train_round1(device: str = "0", epochs: int = 18) -> None:
    from ultralytics import YOLO

    print("\n=== STAGE 2: Train Round-1 detector (learn Electronic + retain 6 classes) ===")
    meta = load_meta()
    lbl_root = WORK_DIR / "labels"
    r1_dir = WORK_DIR / "r1_dataset"
    if r1_dir.exists():
        shutil.rmtree(r1_dir)
    for sp in ("train", "val"):
        (r1_dir / sp / "images").mkdir(parents=True, exist_ok=True)
        (r1_dir / sp / "labels").mkdir(parents=True, exist_ok=True)

    rng = random.Random(42)
    train_list: list[Path] = []
    val_list: list[Path] = []

    for cid, cname in enumerate(CLASSES):
        hand_items, high_items = [], []
        for ip in list_class_images(cname):
            key = f"{cname.lower()}/{ip.name}"
            info = meta.get(key)
            if not info or info["n_boxes"] <= 0:
                continue
            lp = lbl_root / cname.lower() / f"{ip.stem}.txt"
            if not lp.exists():
                continue
            if info["source"] == "hand":
                hand_items.append((ip, lp))
            elif info["conf"] >= 0.55:
                high_items.append((ip, lp))

        if cid == 1:  # Electronic: all hand-labeled seeds (80% train x6, 20% val)
            rng.shuffle(hand_items)
            n_val = max(8, len(hand_items) // 5)
            va = hand_items[:n_val]
            tr = hand_items[n_val:]
            for ip, lp in va:
                dst_i = r1_dir / "val" / "images" / ip.name
                link_or_copy(ip, dst_i)
                shutil.copy2(lp, r1_dir / "val" / "labels" / lp.name)
                val_list.append(dst_i)
            for rep in range(6):  # oversample Electronic seeds x6 to match ~300/class
                for ip, lp in tr:
                    stem = f"{ip.stem}_r{rep}" if rep > 0 else ip.stem
                    dst_i = r1_dir / "train" / "images" / f"{stem}{ip.suffix}"
                    link_or_copy(ip, dst_i)
                    shutil.copy2(lp, r1_dir / "train" / "labels" / f"{stem}.txt")
                    train_list.append(dst_i)
            print(f"  {cname:10s}: hand={len(hand_items)} -> train={len(tr)*6} (x6), val={len(va)}")
        else:
            rng.shuffle(high_items)
            pool = hand_items + high_items[: max(0, 320 - len(hand_items))]
            n_val = min(40, max(10, len(pool) // 8))
            va = pool[-n_val:]
            tr = pool[:-n_val]
            for ip, lp in va:
                dst_i = r1_dir / "val" / "images" / ip.name
                link_or_copy(ip, dst_i)
                shutil.copy2(lp, r1_dir / "val" / "labels" / lp.name)
                val_list.append(dst_i)
            for ip, lp in tr:
                dst_i = r1_dir / "train" / "images" / ip.name
                link_or_copy(ip, dst_i)
                shutil.copy2(lp, r1_dir / "train" / "labels" / lp.name)
                train_list.append(dst_i)
            print(f"  {cname:10s}: train={len(tr)}, val={len(va)}")

    names_block = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    yaml_path = r1_dir / "data.yaml"
    yaml_path.write_text(
        f"path: {r1_dir.resolve().as_posix()}\n"
        f"train: train/images\n"
        f"val: val/images\n\n"
        f"names:\n{names_block}\n",
        encoding="utf-8",
    )

    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")
    model = YOLO(str(INIT_WEIGHTS))
    model.train(
        data=str(yaml_path),
        epochs=epochs,
        imgsz=640,
        batch=4,
        nbs=32,
        optimizer="SGD",
        lr0=0.004,
        lrf=0.05,
        cos_lr=True,
        momentum=0.937,
        weight_decay=0.001,
        freeze=6,
        dropout=0.10,
        patience=8,
        workers=0,
        cache=False,
        amp=True,
        mosaic=0.8,
        close_mosaic=4,
        mixup=0.0,
        degrees=12.0,
        scale=0.35,
        fliplr=0.5,
        plots=False,
        device=device,
        project=str(ROOT / "ml" / "runs"),
        name="al_round1",
        exist_ok=True,
    )
    print(f"Stage 2 complete! Weights: {R1_RUN_DIR / 'weights' / 'best.pt'}")


def stage3_autolabel_electronic(device: str = "0", conf: float = 0.25) -> None:
    from ultralytics import YOLO

    print("\n=== STAGE 3: Auto-label remaining Electronic images + build review_needed/ ===")
    r1_weights = R1_RUN_DIR / "weights" / "best.pt"
    if not r1_weights.exists():
        raise FileNotFoundError(f"Missing Round-1 weights: {r1_weights}")

    meta = load_meta()
    lbl_root = WORK_DIR / "labels"
    model = YOLO(str(r1_weights))

    # 3a. Auto-label remaining Electronic images (cid=1)
    todo_e = [
        ip for ip in list_class_images("Electronic")
        if meta.get(f"electronic/{ip.name}", {}).get("source") != "hand"
    ]
    det_ok, det_low, missed = 0, 0, 0
    for i in range(0, len(todo_e), 32):
        batch = todo_e[i : i + 32]
        results = model.predict(
            [str(p) for p in batch],
            conf=conf,
            iou=0.50,
            imgsz=640,
            device=device,
            verbose=False,
        )
        for ip, r in zip(batch, results):
            key = f"electronic/{ip.name}"
            boxes = []
            max_c = 0.0
            if r.boxes is not None and len(r.boxes) > 0:
                xywhn = r.boxes.xywhn.cpu().numpy()
                confs = r.boxes.conf.cpu().numpy()
                order = confs.argsort()[::-1]
                for idx in order[:3]:
                    cval = float(confs[idx])
                    if idx != order[0] and cval < 0.35:
                        continue
                    cx, cy, bw, bh = [clamp01(float(v)) for v in xywhn[idx]]
                    if bw >= 0.02 and bh >= 0.02:
                        boxes.append((1, cx, cy, bw, bh))
                        max_c = max(max_c, cval)
            if boxes:
                write_yolo_txt(lbl_root / "electronic" / f"{ip.stem}.txt", boxes)
                meta[key] = {"source": "auto_r1", "conf": round(max_c, 4), "n_boxes": len(boxes), "cls_id": 1}
                if max_c >= 0.45:
                    det_ok += 1
                else:
                    det_low += 1
            else:
                meta[key] = {"source": "missed", "conf": 0.0, "n_boxes": 0, "cls_id": 1}
                missed += 1
    print(f"  Electronic : total={len(todo_e):4d} | ok(>=0.45)={det_ok:4d} | low(<0.45)={det_low:3d} | missed={missed:3d}")

    # 3b. Export low-conf (<0.40) and missed images to review_needed/ for optional quick X-AnyLabeling review
    rev_dir = WORK_DIR / "review_needed"
    if rev_dir.exists():
        shutil.rmtree(rev_dir)
    rev_dir.mkdir(parents=True, exist_ok=True)
    (rev_dir / "classes.txt").write_text("\n".join(CLASSES) + "\n", encoding="utf-8")
    rev_counts = Counter()
    for cid, cname in enumerate(CLASSES):
        for ip in list_class_images(cname):
            key = f"{cname.lower()}/{ip.name}"
            info = meta.get(key)
            if not info or info["source"] == "hand":
                continue
            if info["source"] == "missed" or info["conf"] < 0.40:
                dst_i = rev_dir / ip.name
                link_or_copy(ip, dst_i)
                lp = lbl_root / cname.lower() / f"{ip.stem}.txt"
                boxes = []
                if lp.exists():
                    for line in lp.read_text(encoding="utf-8").splitlines():
                        p = line.split()
                        if len(p) == 5:
                            boxes.append((int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4])))
                write_xany_json(ip, rev_dir / f"{ip.stem}.json", boxes)
                rev_counts[cname] += 1

    save_meta(meta)
    print("Review needed (<0.40 or missed) exported to data/dataset/al_work/review_needed/:", dict(rev_counts))


def stage4_build_base(val_ratio: float = 0.15) -> None:
    print("\n=== STAGE 4: Rebuild data/dataset/base/ (stratified 85/15 split, 7 classes) ===")
    meta = load_meta()
    lbl_root = WORK_DIR / "labels"

    for sp in ("train", "val"):
        sp_dir = BASE_DIR / sp
        if sp_dir.exists():
            shutil.rmtree(sp_dir)
        (sp_dir / "images").mkdir(parents=True, exist_ok=True)
        (sp_dir / "labels").mkdir(parents=True, exist_ok=True)

    rng = random.Random(42)
    tot_tr, tot_va, tot_skip = 0, 0, 0
    for cid, cname in enumerate(CLASSES):
        items = []
        for ip in list_class_images(cname):
            key = f"{cname.lower()}/{ip.name}"
            info = meta.get(key)
            lp = lbl_root / cname.lower() / f"{ip.stem}.txt"
            if not info or info["n_boxes"] <= 0 or not lp.exists():
                tot_skip += 1
                continue
            items.append((ip, lp))
        rng.shuffle(items)
        n_val = max(1, int(round(len(items) * val_ratio)))
        va = items[:n_val]
        tr = items[n_val:]
        for ip, lp in tr:
            link_or_copy(ip, BASE_DIR / "train" / "images" / ip.name)
            shutil.copy2(lp, BASE_DIR / "train" / "labels" / lp.name)
        for ip, lp in va:
            link_or_copy(ip, BASE_DIR / "val" / "images" / ip.name)
            shutil.copy2(lp, BASE_DIR / "val" / "labels" / lp.name)
        tot_tr += len(tr)
        tot_va += len(va)
        print(f"  {cname:10s}: total={len(items):4d} -> train={len(tr):4d}, val={len(va):3d}")

    names_block = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    (BASE_DIR / "data.yaml").write_text(
        f"train: train/images\nval: val/images\n\nnames:\n{names_block}\n",
        encoding="utf-8",
    )
    print(f"DONE! data/dataset/base rebuilt: train={tot_tr}, val={tot_va}, skipped_missed={tot_skip}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["1", "2", "3", "4", "all"])
    ap.add_argument("--device", default="0")
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--conf", type=float, default=0.25)
    a = ap.parse_args()

    if a.stage in ("1", "all"):
        stage1_seeds_and_existing6(device=a.device, conf=a.conf)
    if a.stage in ("2", "all"):
        stage2_train_round1(device=a.device, epochs=a.epochs)
    if a.stage in ("3", "all"):
        stage3_autolabel_electronic(device=a.device, conf=a.conf)
    if a.stage in ("4", "all"):
        stage4_build_base()


if __name__ == "__main__":
    main()
