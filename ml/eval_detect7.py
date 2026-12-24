"""Evaluate the detector on labelled photos and suggest the server thresholds (det_conf, det_tau).

    python ml/eval_detect7.py                          val split of data/detect with the model the server uses
    python ml/eval_detect7.py --data data/review/done_X  --split ""   any YOLO folder (images/ + labels/) e.g. real tray photos
    python ml/eval_detect7.py --weights yolo_detect_new/weights/best.pt --device 0

Reports (printed and written to data/review/eval_detect7.md + .json):
  * per raw class (Battery, Electronic, Mask, Metal, Paper, Plastic): precision / recall / F1 at the suggested det_conf
  * the 7x7 confusion matrix, with a 'bg' row/column (missed objects / false detections on the background)
  * the 4-bin confusion matrix: what really matters for the sorter (Paper, E-waste, Other, Plastic)
  * det_conf: the confidence that gives the best macro-F1
  * det_tau: the lowest confidence from which the BIN decision is right >= --target of the time, and how many items it keeps
Paste the two numbers into server/models/det_metrics.json ("conf", "tau") or into Settings in the web UI.
Run it on photos taken with the real camera and tray: the validation split of the training set is too optimistic.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
BIN_OF = {"paper": "Paper", "battery": "E-waste", "electronic": "E-waste", "plastic": "Plastic"}   # Mask & Metal -> 'Other'


def bin_name(raw: str) -> str:
    return BIN_OF.get(raw.strip().lower(), "Other")


# ---------------------------------------------------------------- pure logic (unit-tested in server/tests/test_ml_tools.py)

def match(gt_cls, gt_box, pr_cls, pr_box, pr_conf, conf: float, iou_thr: float = 0.5):
    """Greedy match of predictions >= conf to ground truth by IoU (class ignored, so a wrong class shows as confusion).
    Returns [(gt_index or -1, pred_index or -1)]; -1 on the gt side = false detection, on the pred side = missed."""
    from al_review import iou_xywh
    gt_box, pr_box = np.asarray(gt_box, float).reshape(-1, 4), np.asarray(pr_box, float).reshape(-1, 4)
    pr_conf = np.asarray(pr_conf, float).reshape(-1)
    keep = [i for i in np.argsort(-pr_conf) if pr_conf[i] >= conf]
    iou = iou_xywh(gt_box, pr_box)
    used, pairs = set(), []
    for p in keep:
        order = np.argsort(-iou[:, p]) if len(gt_box) else []
        g = next((int(g) for g in order if g not in used and iou[g, p] >= iou_thr), -1)
        if g >= 0:
            used.add(g)
        pairs.append((g, int(p)))
    pairs += [(g, -1) for g in range(len(gt_box)) if g not in used]
    return pairs


def confusion(images: list, n: int, conf: float, iou_thr: float = 0.5) -> np.ndarray:
    """images: [{gt_cls, gt_box, pr_cls, pr_box, pr_conf}]. (n+1)x(n+1): rows = truth, cols = prediction, last = background."""
    m = np.zeros((n + 1, n + 1), int)
    for im in images:
        gt_cls, pr_cls = np.asarray(im["gt_cls"], int).reshape(-1), np.asarray(im["pr_cls"], int).reshape(-1)
        for g, p in match(im["gt_cls"], im["gt_box"], pr_cls, im["pr_box"], im["pr_conf"], conf, iou_thr):
            m[gt_cls[g] if g >= 0 else n, pr_cls[p] if p >= 0 else n] += 1
    return m


def prf(m: np.ndarray) -> list[dict]:
    n = m.shape[0] - 1
    out = []
    for c in range(n):
        tp, fp, fn = int(m[c, c]), int(m[:, c].sum() - m[c, c]), int(m[c, :].sum() - m[c, c])
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        out.append({"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0, "support": int(m[c, :].sum())})
    return out


def collapse(m: np.ndarray, names: list[str]) -> tuple[np.ndarray, list[str]]:
    """N x N (+bg) -> bins x bins (+bg)."""
    bins = sorted({bin_name(n) for n in names}, key=["Paper", "E-waste", "Other", "Plastic"].index)
    idx = [bins.index(bin_name(n)) for n in names] + [len(bins)]
    out = np.zeros((len(bins) + 1, len(bins) + 1), int)
    for i in range(m.shape[0]):
        for j in range(m.shape[1]):
            out[idx[i], idx[j]] += m[i, j]
    return out, bins


def best_conf(images: list, n: int, grid=None) -> tuple[float, list[dict]]:
    """det_conf = the confidence with the best macro-F1 over the classes that have ground truth."""
    grid = grid if grid is not None else [round(x, 2) for x in np.arange(0.10, 0.91, 0.05)]
    sweep = []
    for t in grid:
        stats = prf(confusion(images, n, t))
        used = [s["f1"] for s in stats if s["support"]]
        sweep.append({"conf": t, "macro_f1": float(np.mean(used)) if used else 0.0})
    best = max(sweep, key=lambda s: (round(s["macro_f1"], 4), -s["conf"]))
    return best["conf"], sweep


def best_tau(images: list, names: list[str], conf: float, target: float = 0.95, iou_thr: float = 0.5) -> dict:
    """det_tau = lowest confidence from which the BIN of the best box is right >= target of the time.
    Items below tau go to 'Rác khác' (safe), so a higher tau trades coverage for fewer wrong bins."""
    rows = []   # (confidence of the best box, bin correct?)
    for im in images:
        gt_cls = np.asarray(im["gt_cls"], int).reshape(-1)
        for g, p in match(im["gt_cls"], im["gt_box"], im["pr_cls"], im["pr_box"], im["pr_conf"], conf, iou_thr):
            if g >= 0 and p >= 0:
                rows.append((float(np.asarray(im["pr_conf"])[p]),
                             bin_name(names[int(np.asarray(im["pr_cls"], int)[p])]) == bin_name(names[gt_cls[g]])))
    if not rows:
        return {"tau": None, "coverage": 0.0, "bin_accuracy": 0.0, "items": 0}
    rows.sort()
    conf_arr, ok = np.array([r[0] for r in rows]), np.array([r[1] for r in rows], float)
    for t in np.unique(np.round(conf_arr, 2)):
        sel = conf_arr >= t
        if ok[sel].mean() >= target:
            return {"tau": float(t), "coverage": float(sel.mean()), "bin_accuracy": float(ok[sel].mean()), "items": len(rows)}
    return {"tau": float(conf_arr.max()), "coverage": 0.0, "bin_accuracy": float(ok.mean()), "items": len(rows),
            "note": f"bin accuracy never reaches {target:.0%}: more data / better labels first"}


# ---------------------------------------------------------------- command line

def collect(a, names: list[str]) -> list[dict]:
    from al_review import read_labels, prediction_arrays
    from ultralytics import YOLO
    base = a.data / a.split if a.split else a.data
    img_dir, lab_dir = base / "images", base / "labels"
    imgs = sorted(p for p in img_dir.iterdir() if p.suffix.lower() in IMG_EXT)
    if a.limit:
        imgs = imgs[:a.limit]
    print(f"{len(imgs)} images in {img_dir}")
    model, out = YOLO(str(a.weights)), []
    # Ultralytics treats an explicit list of paths as a single in-memory batch.
    batch_size = 4
    for start in range(0, len(imgs), batch_size):
        batch = imgs[start:start + batch_size]
        results = model.predict([str(p) for p in batch], conf=0.05, iou=0.5, imgsz=a.imgsz,
                                device=a.device, stream=True, verbose=False)
        for path, r in zip(batch, results, strict=True):
            gc, gb = read_labels(lab_dir / f"{path.stem}.txt")
            pc, pb, confidence = prediction_arrays(r, names)
            out.append({"gt_cls": gc, "gt_box": gb, "pr_cls": pc, "pr_box": pb, "pr_conf": confidence})
    return out


def table(m: np.ndarray, names: list[str]) -> str:
    cols = names + ["bg"]
    head = "| truth \\ pred | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols) + "\n"
    return head + "\n".join(f"| **{cols[i]}** | " + " | ".join(str(int(v)) for v in m[i]) + " |" for i in range(len(cols))) + "\n"


def report(images: list, names: list[str], target: float) -> tuple[str, dict]:
    n = len(names)
    conf, sweep = best_conf(images, n)
    m = confusion(images, n, conf)
    stats = prf(m)
    bm, bins = collapse(m, names)
    tau = best_tau(images, names, conf, target)
    lines = [f"# Detector evaluation ({len(images)} images, {sum(len(i['gt_cls']) for i in images)} objects)\n",
             f"Suggested **det_conf = {conf:.2f}**, **det_tau = {tau['tau'] if tau['tau'] is None else round(tau['tau'], 2)}**"
             f" (bin accuracy {tau['bin_accuracy']:.1%}, keeps {tau['coverage']:.0%} of items; target {target:.0%})\n"
             + (f"\n> {tau['note']}\n" if tau.get("note") else ""),
             f"## Per class (raw, {n})\n| class | support | precision | recall | F1 |\n|---|---|---|---|---|\n"
             + "\n".join(f"| {names[i]} | {s['support']} | {s['precision']:.1%} | {s['recall']:.1%} | {s['f1']:.1%} |" for i, s in enumerate(stats)),
             f"\n## Confusion {n} classes (rows = truth)\n" + table(m, names),
             "## Confusion 4 bins (what the sorter decides)\n" + table(bm, bins),
             "## det_conf sweep (macro-F1)\n" + " ".join(f"{s['conf']:.2f}:{s['macro_f1']:.3f}" for s in sweep) + "\n"]
    data = {"conf": conf, "tau": tau["tau"], "bin_accuracy": tau["bin_accuracy"], "coverage": tau["coverage"],
            "per_class": {names[i]: {k: round(v, 4) if isinstance(v, float) else v for k, v in s.items()} for i, s in enumerate(stats)}}
    return "\n".join(lines), data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "dataset" / "base")
    ap.add_argument("--split", default="val", help="sub-folder with images/ and labels/ ('' = --data itself)")
    ap.add_argument("--weights", type=Path, default=ROOT / "server" / "models" / "trashnet-det.pt")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "review")
    ap.add_argument("--target", type=float, default=0.95, help="wanted accuracy of the bin decision for det_tau")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--device", default=None)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    from al_review import read_names
    yaml_path = (
        a.data / "data.yaml"
        if (a.data / "data.yaml").exists()
        else (
            a.data / "data_stage1.yaml"
            if (a.data / "data_stage1.yaml").exists()
            else ROOT / "data" / "dataset" / "base" / "data.yaml"
        )
    )
    names = read_names(yaml_path)
    text, data = report(collect(a, names), names, a.target)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "eval_detect7.md").write_text(text, "utf-8")
    (a.out / "eval_detect7.json").write_text(json.dumps(data, indent=2), "utf-8")
    print(text)
    print(f"\nWritten to {a.out / 'eval_detect7.md'}")


if __name__ == "__main__":
    main()
