r"""Train YOLO11n detection (supports both standard 2-stage and OV2640 domain 2-stage fine-tuning).

Standard mode:
    python ml/train_detect.py --device 0

OV2640 domain fine-tuning mode (SPEC_OV2640_DOMAIN.md):
    .\server\.venv\Scripts\python.exe ml\train_detect.py --ov2640 --batch 8 --device 0
"""
import argparse
from pathlib import Path

from common import ROOT

AUG_STD = dict(hsv_h=0.02, hsv_s=0.5, hsv_v=0.5, degrees=15, translate=0.1, scale=0.5, fliplr=0.5, flipud=0.5,
               mosaic=1.0, mixup=0.1, erasing=0.2, close_mosaic=15)

AUG_OV_S1 = dict(hsv_h=0.02, hsv_s=0.5, hsv_v=0.5, degrees=15, translate=0.1, scale=0.5, fliplr=0.5, flipud=0.5,
                 mosaic=0.6, mixup=0.0, erasing=0.15, close_mosaic=8)

AUG_OV_S2 = dict(hsv_h=0.02, hsv_s=0.5, hsv_v=0.5, degrees=15, translate=0.1, scale=0.4, fliplr=0.5, flipud=0.5,
                 mosaic=0.2, mixup=0.0, erasing=0.1, close_mosaic=8)


def run(data: Path, imgsz=640, epochs1=30, epochs2=120, batch=16, device="0", model="yolo11n.pt",
        ov2640=False, stage1_yaml: Path | None = None, stage2_yaml: Path | None = None, workers=4) -> Path:
    from ultralytics import YOLO
    runs = ROOT / "ml" / "runs"

    if ov2640:
        ov_root = ROOT / "data" / "detect_ov2640"
        y1 = str(stage1_yaml or (ov_root / "data_stage1.yaml"))
        y2 = str(stage2_yaml or (ov_root / "data_stage2.yaml"))
        init_model = model if model != "yolo11n.pt" else str(ROOT / "yolo_detect_new" / "weights" / "best.pt")

        print(f"[OV2640 Stage 1] init={init_model} data={y1} epochs={epochs1} batch={batch}")
        m = YOLO(init_model)
        m.train(data=y1, imgsz=imgsz, epochs=epochs1, batch=batch, nbs=32, device=device, workers=workers,
                optimizer="SGD", lr0=0.005, lrf=0.05, plots=False,
                project=str(runs), name="ov2640_stage1", exist_ok=True, patience=10, **AUG_OV_S1)

        s1_best = runs / "ov2640_stage1" / "weights" / "best.pt"
        print(f"[OV2640 Stage 2] init={s1_best} data={y2} epochs={epochs2} batch={batch}")
        m = YOLO(str(s1_best))
        m.train(data=y2, imgsz=imgsz, epochs=epochs2, batch=batch, nbs=32, device=device, workers=workers,
                optimizer="SGD", lr0=0.001, lrf=0.05, plots=False,
                project=str(runs), name="ov2640_stage2", exist_ok=True, patience=10, **AUG_OV_S2)
        return runs / "ov2640_stage2" / "weights" / "best.pt"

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
    ap.add_argument("--ov2640", action="store_true", help="Run 2-stage OV2640 domain fine-tuning")
    ap.add_argument("--stage1-yaml", type=Path, default=None)
    ap.add_argument("--stage2-yaml", type=Path, default=None)
    ap.add_argument("--model", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--epochs1", type=int, default=35)
    ap.add_argument("--epochs2", type=int, default=25)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--device", default="0")
    a = ap.parse_args()
    print(run(a.data, a.imgsz, a.epochs1, a.epochs2, a.batch, a.device, a.model,
              ov2640=a.ov2640, stage1_yaml=a.stage1_yaml, stage2_yaml=a.stage2_yaml, workers=a.workers))
