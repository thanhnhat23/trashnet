"""Active learning: rank pseudo-labelled images (p2_*) so people review the worst ones first.

    python ml/al_review.py                      score data/detect/train/images/p2_* with yolo_detect_new best.pt
    python ml/al_review.py --top 300 --copy     also copy the 300 worst to data/review/batch/ for labelling
    python ml/al_review.py --merge              after fixing them: copy the corrected labels back, mark reviewed
    python ml/al_review.py --pool               round 3: take the frames the running server saved (server/var/al_pool) +
                                                the empty-tray photos into data/review/batch; fix them, then --merge adds
                                                them to data/detect/train as al3_* (empty-tray photos = background samples)

The model is run again on each image and compared with the label file:
  miss      a labelled box where the model now finds nothing
  class     the model sees another class on that box (or prefers it)
  low_conf  same class but confidence < --low
  confused  same class but another class is close behind (margin < 0.3)
  extra     the model finds a confident object with no label (missing label or duplicate box)
score = 1 - (conf of the labelled class - best conf of any other class) on the worst box, so 1 = surely wrong.

Output: data/review/p2_review.csv (worst first). Open data/review/batch/images in X-AnyLabeling or labelImg (YOLO,
classes.txt included), fix or delete boxes, then run --merge. Merged images are listed in data/review/reviewed.txt
and skipped by later runs.
"""
import argparse
import csv
import shutil
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
IOU_MATCH = 0.5      # prediction belongs to a labelled box
IOU_EXTRA = 0.3      # prediction overlaps no labelled box -> "extra"
CONFUSED_MARGIN = 0.3


# ---------------------------------------------------------------- pure logic (unit-tested in ml/tests)

def iou_xywh(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """IoU matrix between boxes in normalised (cx, cy, w, h)."""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    a1, a2 = a[:, None, :2] - a[:, None, 2:] / 2, a[:, None, :2] + a[:, None, 2:] / 2
    b1, b2 = b[None, :, :2] - b[None, :, 2:] / 2, b[None, :, :2] + b[None, :, 2:] / 2
    inter = np.clip(np.minimum(a2, b2) - np.maximum(a1, b1), 0, None).prod(-1)
    union = a[:, None, 2:].prod(-1) + b[None, :, 2:].prod(-1) - inter
    return inter / np.maximum(union, 1e-9)


def score_image(gt_cls, gt_box, pr_cls, pr_box, pr_conf, low: float = 0.5) -> dict:
    """Compare one image's labels with fresh predictions. Returns score (0 = fine, 1 = surely wrong) and reasons."""
    gt_cls, pr_cls = np.asarray(gt_cls, int).reshape(-1), np.asarray(pr_cls, int).reshape(-1)
    gt_box, pr_box = np.asarray(gt_box, float).reshape(-1, 4), np.asarray(pr_box, float).reshape(-1, 4)
    pr_conf = np.asarray(pr_conf, float).reshape(-1)
    iou = iou_xywh(gt_box, pr_box)
    score, reasons, confs = 0.0, set(), []
    for g, c in enumerate(gt_cls):
        near = iou[g] >= IOU_MATCH
        same = float(pr_conf[near & (pr_cls == c)].max(initial=0.0))
        other = float(pr_conf[near & (pr_cls != c)].max(initial=0.0))
        confs.append(same)
        if not near.any():
            reasons.add("miss")
        elif same == 0.0 or other >= same:
            reasons.add("class")
        elif same < low:
            reasons.add("low_conf")
        elif same - other < CONFUSED_MARGIN:
            reasons.add("confused")
        score = max(score, float(np.clip(1.0 - (same - other), 0.0, 1.0)))
    for p in range(len(pr_cls)):
        if pr_conf[p] >= low and (len(gt_cls) == 0 or iou[:, p].max() < IOU_EXTRA):
            reasons.add("extra")
            score = max(score, float(pr_conf[p]))
    return {"score": round(score, 4), "reasons": "+".join(sorted(reasons)),
            "min_conf": round(min(confs), 4) if confs else None}


def read_labels(path: Path):
    cls, box = [], []
    if path.exists():
        for ln in path.read_text("utf-8").splitlines():
            p = ln.split()
            if len(p) >= 5:
                cls.append(int(float(p[0])))
                box.append([float(v) for v in p[1:5]])
    return np.array(cls, int), np.array(box, float).reshape(-1, 4)


def prediction_arrays(result, names):
    """Map by name so old checkpoint IDs never become a different class."""
    b = result.boxes
    ids = np.array([names.index(result.names[int(i)]) if result.names[int(i)] in names else -1
                    for i in b.cls.tolist()], dtype=int)
    keep = ids >= 0
    return ids[keep], b.xywhn.cpu().numpy()[keep], b.conf.cpu().numpy()[keep]


def read_names(yaml_path: Path) -> list[str]:
    import yaml
    names = yaml.safe_load(yaml_path.read_text("utf-8"))["names"]
    return [names[i] for i in sorted(names)] if isinstance(names, dict) else list(names)


# ---------------------------------------------------------------- commands

def default_weights() -> Path:
    for p in (ROOT / "yolo_detect_new" / "weights" / "best.pt", ROOT / "server" / "models" / "trashnet-det.pt"):
        if p.exists():
            return p
    raise SystemExit("No weights found: pass --weights")


def reviewed_set(review: Path) -> set[str]:
    f = review / "reviewed.txt"
    return set(f.read_text("utf-8").split()) if f.exists() else set()


def cmd_score(a) -> None:
    from ultralytics import YOLO
    try:
        import torch
        cuda = torch.cuda.is_available()
    except ImportError:          # ultralytics always brings torch; this only keeps the unit test runnable without it
        cuda = False
    names = read_names(a.data / "data.yaml")
    img_dir, lab_dir = a.data / a.split / "images", a.data / a.split / "labels"
    done = reviewed_set(a.review)
    imgs = sorted(p for p in img_dir.iterdir()
                  if p.suffix.lower() in IMG_EXT and p.name.startswith(a.prefix) and p.name not in done)
    if a.limit:
        imgs = imgs[:a.limit]
    print(f"{len(imgs)} images ({a.prefix}*, {len(done)} already reviewed skipped), weights {a.weights}")
    model, rows, t0 = YOLO(str(a.weights)), [], time.time()
    use_fp16 = (a.device != "cpu") and cuda
    for i in range(0, len(imgs), a.chunk):
        part = imgs[i:i + a.chunk]
        for path, r in zip(part, model.predict([str(p) for p in part], conf=a.conf, iou=0.6, imgsz=a.imgsz,
                                               device=a.device, batch=a.batch,
                                               quantize=16 if use_fp16 else None,
                                               stream=True, verbose=False)):
            gc, gb = read_labels(lab_dir / f"{path.stem}.txt")
            pc, pb, confidence = prediction_arrays(r, names)
            s = score_image(gc, gb, pc, pb, confidence, a.low)
            pred = [f"{names[int(c)]}:{float(p):.2f}" for c, p in zip(pc, confidence) if p >= a.low]
            rows.append({"image": path.name, **s, "labels": "+".join(names[c] for c in gc),
                         "pred": " ".join(pred)})
        n = min(i + a.chunk, len(imgs))
        print(f"  {n}/{len(imgs)}  {n / max(time.time() - t0, 1e-6):.1f} img/s", end="\r")
    print()
    rows.sort(key=lambda r: -r["score"])
    a.review.mkdir(parents=True, exist_ok=True)
    out = a.review / f"{a.prefix.rstrip('_') or 'all'}_review.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:      # utf-8-sig: opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=["rank", "image", "score", "reasons", "min_conf", "labels", "pred"])
        w.writeheader()
        for k, r in enumerate(rows, 1):
            w.writerow({"rank": k, **r})
    bad = [r for r in rows if r["score"] >= a.min_score]
    counts = {}
    for r in bad:
        for why in filter(None, r["reasons"].split("+")):
            counts[why] = counts.get(why, 0) + 1
    print(f"{out}\n{len(bad)}/{len(rows)} images need a look (score >= {a.min_score}): {counts}")
    if a.copy:
        selected = bad[:a.top] if a.top > 0 else bad
        copy_batch(a, [r["image"] for r in selected], names)


def copy_batch(a, images: list[str], names: list[str]) -> None:
    batch = a.review / "batch"
    if batch.exists() and any((batch / "labels").glob("*.txt")):
        raise SystemExit(f"{batch} still has labels: run --merge (or delete the folder) first")
    for sub in ("images", "labels"):
        (batch / sub).mkdir(parents=True, exist_ok=True)
    src = a.data / a.split
    for name in images:
        stem = Path(name).stem
        shutil.copy2(src / "images" / name, batch / "images" / name)
        lab = src / "labels" / f"{stem}.txt"
        (batch / "labels" / f"{stem}.txt").write_text(lab.read_text("utf-8") if lab.exists() else "", "utf-8")
    (batch / "labels" / "classes.txt").write_text("\n".join(names) + "\n", "utf-8")
    (batch / "source.txt").write_text(f"{a.data / a.split}\n", "utf-8")
    print(f"Copied {len(images)} images to {batch}: open it in X-AnyLabeling / labelImg (YOLO), fix, then --merge")


def cmd_pool(a) -> None:
    """Round 3 input: frames the server was unsure about (with its guess as a starting label) and empty-tray photos."""
    pool = a.pool
    found = [p for p in sorted(pool.glob("*.jpg"))] + [p for p in sorted((pool / "empty").glob("*.jpg"))]
    if not found:
        raise SystemExit(f"{pool} has no images: run the server, let it sort, press 'Chụp khay trống' a few times")
    names = read_names(a.data / "data.yaml")
    batch = a.review / "batch"
    if batch.exists() and any((batch / "labels").glob("*.txt")):
        raise SystemExit(f"{batch} still has labels: run --merge (or delete the folder) first")
    for sub in ("images", "labels"):
        (batch / sub).mkdir(parents=True, exist_ok=True)
    rows = []
    for img in found:
        tag = "empty_" if img.parent.name == "empty" else "pool_"
        stem = tag + img.stem
        shutil.copy2(img, batch / "images" / f"{stem}.jpg")
        txt = img.with_suffix(".txt")
        (batch / "labels" / f"{stem}.txt").write_text(txt.read_text("utf-8") if txt.exists() else "", "utf-8")
        meta = {}
        if img.with_suffix(".json").exists():
            import json
            meta = json.loads(img.with_suffix(".json").read_text("utf-8"))
        # Saved guesses from older models have different numeric IDs.
        if meta.get("item") and txt.exists():
            item = meta["item"]
            rows_txt = [f"{names.index(item)} {line.split(maxsplit=1)[1]}" for line in txt.read_text("utf-8").splitlines()
                        if line.strip() and item in names]
            (batch / "labels" / f"{stem}.txt").write_text("".join(row + "\n" for row in rows_txt), "utf-8")
        rows.append({"image": f"{stem}.jpg", "why": meta.get("why", "empty_tray" if tag == "empty_" else ""),
                     "item": meta.get("item") or "", "item_conf": meta.get("item_conf") or "", "src": str(img)})
    (batch / "labels" / "classes.txt").write_text("\n".join(names) + "\n", "utf-8")
    (batch / "pool.txt").write_text(f"{pool}\n", "utf-8")
    a.review.mkdir(parents=True, exist_ok=True)
    with (a.review / "pool_review.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    empties = sum(r["why"] == "empty_tray" for r in rows)
    print(f"Copied {len(rows)} images ({len(rows) - empties} unsure + {empties} empty tray) to {batch}.\n"
          f"Open it in X-AnyLabeling (YOLO): fix the boxes the model guessed, delete the images you do not want "
          f"(keep empty-tray photos with NO box), then run: al_review.py --merge")


def merge_pool(a, batch: Path) -> None:
    pool = Path((batch / "pool.txt").read_text("utf-8").strip())
    dst = a.data / "train"
    for sub in ("images", "labels"):
        (dst / sub).mkdir(parents=True, exist_ok=True)
    exported = batch / "images" / "labels"
    added, dropped = [], []
    for lab in [p for p in (batch / "labels").glob("*.txt") if p.name != "classes.txt"]:
        img = next((p for p in (batch / "images").glob(f"{lab.stem}.*") if p.suffix.lower() in IMG_EXT), None)
        orig_dir = pool / "empty" if lab.stem.startswith("empty_") else pool
        orig = orig_dir / (lab.stem.split("_", 1)[1])
        if img is None:
            dropped.append(lab.stem)
        else:
            fixed = exported / lab.name if (exported / lab.name).exists() else lab
            shutil.copy2(img, dst / "images" / f"al3_{lab.stem}{img.suffix.lower()}")
            shutil.copy2(fixed, dst / "labels" / f"al3_{lab.stem}.txt")
            added.append(lab.stem)
        done = pool / "_merged"
        done.mkdir(exist_ok=True)
        for ext in (".jpg", ".txt", ".json"):          # whatever the decision, the pool must not offer it again
            f = orig.with_suffix(ext)
            if f.exists():
                shutil.move(str(f), str(done / (("empty_" if lab.stem.startswith("empty_") else "") + f.name)))
    (dst.parent / "train.cache").unlink(missing_ok=True)
    (dst / "labels.cache").unlink(missing_ok=True)
    arch = a.review / f"done_{time.strftime('%Y%m%d_%H%M%S')}"
    batch.rename(arch)
    print(f"Added {len(added)} images to {dst} (al3_*), dropped {len(dropped)}. Batch archived to {arch}")


def cmd_merge(a) -> None:
    batch = a.review / "batch"
    if (batch / "pool.txt").exists():
        return merge_pool(a, batch)
    src = Path((batch / "source.txt").read_text("utf-8").strip()) if (batch / "source.txt").exists() else a.data / a.split
    labs = [p for p in (batch / "labels").glob("*.txt") if p.name != "classes.txt"]
    if not labs:
        raise SystemExit(f"Nothing to merge in {batch / 'labels'}")
    exported = batch / "images" / "labels"     # X-AnyLabeling exports YOLO here by default; it wins when present
    merged, dropped = [], []
    for lab in labs:
        img = next((p for p in (batch / "images").glob(f"{lab.stem}.*") if p.suffix.lower() in IMG_EXT), None)
        orig = next((p for p in (src / "images").glob(f"{lab.stem}.*") if p.suffix.lower() in IMG_EXT), None)
        if orig is None:
            continue
        if img is None:                 # reviewer deleted the image from the batch = drop it from the dataset
            orig.unlink()
            (src / "labels" / lab.name).unlink(missing_ok=True)
            dropped.append(orig.name)
        else:
            fixed = exported / lab.name if (exported / lab.name).exists() else lab
            shutil.copy2(fixed, src / "labels" / lab.name)
            merged.append(orig.name)
    with (a.review / "reviewed.txt").open("a", encoding="utf-8") as f:
        f.writelines(n + "\n" for n in merged + dropped)
    (src.parent / f"{src.name}.cache").unlink(missing_ok=True)    # stale YOLO cache would hide the fixes
    (src / "labels.cache").unlink(missing_ok=True)
    done = a.review / f"done_{time.strftime('%Y%m%d_%H%M%S')}"
    batch.rename(done)
    print(f"Merged {len(merged)} labels, dropped {len(dropped)} images. Batch archived to {done}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "dataset" / "base")
    ap.add_argument("--split", default="train")
    ap.add_argument("--prefix", default="p2_", help="only images whose name starts with this ('' = all)")
    ap.add_argument("--weights", type=Path, default=None)
    ap.add_argument("--review", type=Path, default=ROOT / "data" / "review")
    ap.add_argument("--conf", type=float, default=0.05, help="keep weak predictions so disagreements show up")
    ap.add_argument("--low", type=float, default=0.5, help="below this a labelled box counts as low confidence")
    ap.add_argument("--min-score", type=float, default=0.3)
    ap.add_argument("--top", type=int, default=300)
    ap.add_argument("--copy", action="store_true", help="copy the --top worst images to data/review/batch")
    ap.add_argument("--merge", action="store_true", help="put the fixed batch back into the dataset")
    ap.add_argument("--pool", nargs="?", const=ROOT / "server" / "var" / "al_pool", default=None, type=Path,
                    help="take the server's saved unsure frames + empty-tray photos (default server/var/al_pool)")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--chunk", type=int, default=128)
    ap.add_argument("--device", default=None, help="0 for the first GPU, cpu; default: auto")
    ap.add_argument("--limit", type=int, default=0, help="score only the first N images (quick test)")
    a = ap.parse_args()
    if a.merge:
        cmd_merge(a)
    elif a.pool:
        cmd_pool(argparse.Namespace(**{**vars(a), "pool": Path(a.pool)}))
    else:
        a.weights = a.weights or default_weights()
        cmd_score(a)


if __name__ == "__main__":
    main()
