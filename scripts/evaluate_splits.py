"""Audit locally prepared YOLO manifests and evaluate the deployed weights."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import tempfile

os.environ.setdefault("YOLO_OFFLINE", "1")
from ultralytics import YOLO  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/dataset"


def main():
    weights = ROOT / "server/models/trashnet-det.pt"
    names = (DATA / "labeled/classes.txt").read_text().splitlines()
    model = YOLO(weights)
    if list(model.names.values()) != names:
        raise ValueError("Model class order differs from the annotation schema")
    report = {"model_sha256": hashlib.sha256(weights.read_bytes()).hexdigest(), "classes": names}
    hashes = {}
    for split in ("stage1_train", "stage2_train", "val_real", "val_mixed"):
        paths = [Path(p) for p in (DATA / f"{split}.txt").read_text().splitlines() if p]
        unique = sorted(set(paths))
        counts = Counter()
        images = Counter()
        groups = Counter()
        hashes[split] = set()
        for p in unique:
            hashes[split].add(hashlib.sha256(p.read_bytes()).digest())
            groups[p.relative_to(DATA).parts[0]] += 1
            label = p.parent.parent / "labels" / (p.stem + ".txt")
            present = set()
            for row in label.read_text().splitlines():
                if row.strip():
                    name = names[int(row.split()[0])]
                    counts[name] += 1
                    present.add(name)
            images.update(present)
        report[split] = dict(entries=len(paths), unique_paths=len(unique), unique_images=len(hashes[split]),
                             sources=dict(groups), boxes=dict(counts),
                             images_by_class={name: images[name] for name in names})
        print(split, report[split], flush=True)
    report["train_val_overlap"] = len((hashes["stage1_train"] | hashes["stage2_train"]) & hashes["val_mixed"])
    if not hashes["val_real"] <= hashes["val_mixed"]:
        raise ValueError("Camera validation images are missing from mixed validation")
    if not hashes["stage2_train"] <= hashes["stage1_train"]:
        raise ValueError("Stage 2 contains additional images. Review the dataset totals.")
    with tempfile.TemporaryDirectory() as tmp:
        for split in ("val_real", "val_mixed"):
            yaml = Path(tmp) / "data.yaml"
            yaml.write_text(json.dumps(dict(path=DATA.as_posix(), names=names, train="stage1_train.txt",
                                            val=f"{split}.txt")))
            result = model.val(data=str(yaml), imgsz=640, workers=0, batch=8, conf=0.001,
                               iou=0.7, plots=False, verbose=False, project=tmp, name=split)
            report[split]["metrics"] = dict(zip(["precision", "recall", "map50", "map50_95"],
                                                map(float, result.mean_results())))
            report[split]["evaluated_boxes"] = result.nt_per_class.tolist()
            if report[split]["evaluated_boxes"] != [report[split]["boxes"][n] for n in names]:
                raise ValueError(f"Validation counts differ from the annotations in {split}")
    (ROOT / "docs/split-evaluation.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
