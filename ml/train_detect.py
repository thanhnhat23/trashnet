r"""Train YOLO detection with anti-overfitting & anti-forgetting regularization.

Standard mode:
    python ml/train_detect.py --device 0

OV2640 domain fine-tuning mode (anti-overfit: frozen backbone + dropout + weight decay + mixed val):
    .\server\.venv\Scripts\python.exe ml\train_detect.py --ov2640 --batch 4 --workers 0 --device 0
"""
import argparse
import shutil
from pathlib import Path

from common import ROOT
from detect_classes import CLASSES

REPORT_IMAGES = ("results.png", "confusion_matrix.png", "confusion_matrix_normalized.png")


def check_plots(stage: Path) -> None:
    """Verify that YOLO refreshed the plots in the existing stage directory."""
    csv = stage / "results.csv"
    for name in REPORT_IMAGES:
        image = stage / name
        if not image.is_file() or not image.stat().st_size or image.stat().st_mtime_ns < csv.stat().st_mtime_ns:
            raise RuntimeError(f"Missing or stale YOLO plot: {image}")


def publish_results(stage: Path, destination: Path) -> None:
    """Overwrite the project's published report with the completed second stage."""
    check_plots(stage)
    destination.mkdir(parents=True, exist_ok=True)
    for name in (*REPORT_IMAGES, "results.csv", "args.yaml"):
        shutil.copy2(stage / name, destination / name)
    print(f"Updated results in {destination}")


def check_classes(names, source):
    expected = dict(enumerate(CLASSES))
    if isinstance(names, list):
        names = dict(enumerate(names))
    if names != expected:
        raise ValueError(f"{source}: expected {expected}, got {names}")


def check_stage_yaml(path: Path):
    import yaml
    config = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    check_classes(config["names"], path)
    if config.get("nc", len(CLASSES)) != len(CLASSES):
        raise ValueError(f"{path}: nc must be {len(CLASSES)}")


AUG_STD = dict(hsv_h=0.02, hsv_s=0.5, hsv_v=0.5, degrees=15, translate=0.1, scale=0.5, fliplr=0.5, flipud=0.5,
               mosaic=1.0, mixup=0.0, erasing=0.2, close_mosaic=10)

# Strong spatial/occlusion diversity prevents memorizing fixed tray positions or lighting
AUG_OV_S1 = dict(hsv_h=0.025, hsv_s=0.55, hsv_v=0.50, degrees=20, translate=0.15, scale=0.50, fliplr=0.5, flipud=0.5,
                 mosaic=0.8, mixup=0.0, erasing=0.20, close_mosaic=5)

AUG_OV_S2 = dict(hsv_h=0.02, hsv_s=0.45, hsv_v=0.45, degrees=20, translate=0.15, scale=0.45, fliplr=0.5, flipud=0.5,
                 mosaic=0.5, mixup=0.0, erasing=0.20, close_mosaic=4)


def run(data: Path, imgsz=640, epochs1=15, epochs2=12, batch=4, device="0", model="yolo11n.pt",
        ov2640=False, stage1_yaml: Path | None = None, stage2_yaml: Path | None = None, workers=0) -> Path:
    from ultralytics import YOLO
    runs = ROOT / "ml" / "runs"

    if ov2640:
        ov_root = ROOT / "data" / "dataset"
        y1 = str(stage1_yaml or (ov_root / "data_stage1.yaml"))
        y2 = str(stage2_yaml or (ov_root / "data_stage2.yaml"))
        for stage in (y1, y2):
            check_stage_yaml(Path(stage))
        init_model = model if model != "yolo11n.pt" else str(ROOT / "server" / "models" / "trashnet-det.pt")

        # Stage 1: Freeze entire CSPDarknet backbone (layers 0..9) so features learned on 21k dataset are preserved!
        print(f"[OV2640 Anti-Overfit Stage 1] init={init_model} freeze=10 epochs={epochs1} batch={batch}")
        m = YOLO(init_model)
        print(f"Transfer from {m.names} to {CLASSES} (dataset determines the output classes)")
        m.train(
            data=y1, imgsz=imgsz, epochs=epochs1, batch=batch, nbs=32, device=device, workers=workers,
            optimizer="SGD", lr0=0.002, lrf=0.05, cos_lr=True, weight_decay=0.0015, dropout=0.15,
            freeze=10, patience=0, plots=True,
            project=str(runs), name="ov2640_stage1", exist_ok=True, **AUG_OV_S1,
        )

        check_plots(runs / "ov2640_stage1")

        # Stage 2: Keep early/mid backbone frozen (layers 0..5), gentle LR + stronger dropout & weight decay
        s1_best = runs / "ov2640_stage1" / "weights" / "best.pt"
        print(f"[OV2640 Anti-Overfit Stage 2] init={s1_best} freeze=6 epochs={epochs2} batch={batch}")
        m = YOLO(str(s1_best))
        check_classes(m.names, s1_best)
        m.train(
            data=y2, imgsz=imgsz, epochs=epochs2, batch=batch, nbs=32, device=device, workers=workers,
            optimizer="SGD", lr0=0.0005, lrf=0.05, cos_lr=True, weight_decay=0.0015, dropout=0.20,
            freeze=6, patience=0, plots=True,
            project=str(runs), name="ov2640_stage2", exist_ok=True, **AUG_OV_S2,
        )
        best = runs / "ov2640_stage2" / "weights" / "best.pt"
        check_classes(YOLO(str(best)).names, best)
        publish_results(runs / "ov2640_stage2", ROOT / "yolo_detect_new" / "results")
        return best

    yaml = str(data / "data.yaml")
    m = YOLO(model)
    m.train(data=yaml, imgsz=imgsz, epochs=epochs1, batch=batch, device=device, workers=workers,
            project=str(runs), name="det_stage1", exist_ok=True, freeze=10, patience=15, **AUG_STD)
    m = YOLO(str(runs / "det_stage1" / "weights" / "best.pt"))
    m.train(data=yaml, imgsz=imgsz, epochs=epochs2, batch=batch, device=device, workers=workers,
            project=str(runs), name="det_stage2", exist_ok=True, lr0=0.002, lrf=0.05, patience=30, **AUG_STD)
    return runs / "det_stage2" / "weights" / "best.pt"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=ROOT / "ml" / "data" / "trashnet_det")
    ap.add_argument("--ov2640", action="store_true", help="Run 2-stage OV2640 anti-overfit fine-tuning")
    ap.add_argument("--stage1-yaml", type=Path, default=None)
    ap.add_argument("--stage2-yaml", type=Path, default=None)
    ap.add_argument("--model", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--epochs1", type=int, default=15)
    ap.add_argument("--epochs2", type=int, default=12)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--device", default="0")
    a = ap.parse_args()
    print(run(a.data, a.imgsz, a.epochs1, a.epochs2, a.batch, a.device, a.model,
              ov2640=a.ov2640, stage1_yaml=a.stage1_yaml, stage2_yaml=a.stage2_yaml, workers=a.workers))
