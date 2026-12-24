r"""Auto-label raw ESP32-CAM OV2640 images into YOLO HBB format for X-AnyLabeling review.

Usage:
    .\server\.venv\Scripts\python.exe ml\auto_label_ov2640.py
    .\server\.venv\Scripts\python.exe ml\auto_label_ov2640.py --src data/esp32_raw_data --out data/detect_ov2640/autolabel --conf 0.20
"""
from __future__ import annotations

import argparse
import shutil
from collections import defaultdict
from pathlib import Path

from ultralytics import YOLO

from detect_classes import CLASSES
FOLDER_TO_ID = {name.lower(): idx for idx, name in enumerate(CLASSES)}
IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def main() -> None:
    p = argparse.ArgumentParser(description="Auto-label ESP32-CAM raw class folders into YOLO HBB format.")
    p.add_argument("--src", type=Path, default=Path("data/dataset/raw"), help="Root folder containing per-class subdirs")
    p.add_argument("--out", type=Path, default=Path("data/dataset/labeled"), help="Output folder (images/, labels/, classes.txt)")
    p.add_argument("--weights", type=Path, default=Path("yolo_detect_new/weights/best.pt"), help="YOLO detection weights")
    p.add_argument("--conf", type=float, default=0.20, help="Confidence threshold (lower catches faint objects on white tray)")
    p.add_argument("--iou", type=float, default=0.50, help="NMS IoU threshold")
    p.add_argument("--imgsz", type=int, default=640, help="Inference image size")
    p.add_argument("--device", default="0", help="Device (0 for GPU, cpu for CPU)")
    p.add_argument("--keep-pred-class", action="store_true", help="Keep YOLO's predicted class instead of overriding with folder class")
    args = p.parse_args()

    out_img = args.out / "images"
    out_lbl = args.out / "labels"
    out_img.mkdir(parents=True, exist_ok=True)
    out_lbl.mkdir(parents=True, exist_ok=True)
    (args.out / "classes.txt").write_text("\n".join(CLASSES) + "\n", encoding="utf-8")

    # Gather images per class folder
    items: list[tuple[Path, int, str]] = []
    for sub in sorted(args.src.iterdir()):
        if not sub.is_dir():
            continue
        cid = FOLDER_TO_ID.get(sub.name.lower())
        if cid is None:
            print(f"[skip] Unknown class folder: {sub.name}")
            continue
        for img in sorted(sub.iterdir()):
            if img.is_file() and img.suffix.lower() in IMG_EXTS:
                items.append((img, cid, CLASSES[cid]))

    if not items:
        raise SystemExit(f"No images found under {args.src}")

    print(f"Loading {args.weights} ... ({len(items)} images)")
    model = YOLO(str(args.weights))

    stats = defaultdict(lambda: {"total": 0, "detected": 0, "missed": 0, "boxes": 0, "cls_fixed": 0, "multi": 0})
    missed_files: list[str] = []
    multi_files: list[str] = []

    batch_size = 16
    for start in range(0, len(items), batch_size):
        chunk = items[start : start + batch_size]
        paths = [str(x[0]) for x in chunk]
        try:
            results = model.predict(paths, imgsz=args.imgsz, conf=args.conf, iou=args.iou, device=args.device, verbose=False)
        except Exception:
            results = model.predict(paths, imgsz=args.imgsz, conf=args.conf, iou=args.iou, device="cpu", verbose=False)

        for (src_path, folder_cid, cls_name), res in zip(chunk, results):
            dst_name = src_path.name
            if (out_img / dst_name).exists() and (out_img / dst_name).stat().st_size != src_path.stat().st_size:
                dst_name = f"{cls_name.lower()}_{src_path.name}"
            shutil.copy2(src_path, out_img / dst_name)

            lines: list[str] = []
            st = stats[cls_name]
            st["total"] += 1

            boxes = res.boxes
            if boxes is not None and len(boxes) > 0:
                st["detected"] += 1
                if len(boxes) > 1:
                    st["multi"] += 1
                    multi_files.append(f"{dst_name} ({len(boxes)} boxes)")
                xywhn = boxes.xywhn.cpu().tolist()
                clss = [int(c) for c in boxes.cls.cpu().tolist()]
                for (xc, yc, w, h), pred_cid in zip(xywhn, clss):
                    pred_cid = FOLDER_TO_ID.get(res.names[pred_cid].lower(), folder_cid)
                    use_cid = pred_cid if args.keep_pred_class else folder_cid
                    if not args.keep_pred_class and pred_cid != folder_cid:
                        st["cls_fixed"] += 1
                    lines.append(f"{use_cid} {xc:.6f} {yc:.6f} {w:.6f} {h:.6f}")
                    st["boxes"] += 1
            else:
                st["missed"] += 1
                missed_files.append(f"{cls_name}/{dst_name}")

            (out_lbl / (Path(dst_name).stem + ".txt")).write_text(
                ("\n".join(lines) + "\n") if lines else "", encoding="utf-8"
            )

    # Write markdown report
    total_img = sum(s["total"] for s in stats.values())
    total_det = sum(s["detected"] for s in stats.values())
    total_miss = sum(s["missed"] for s in stats.values())
    total_fix = sum(s["cls_fixed"] for s in stats.values())

    md = [
        "# Auto-Label Report (ESP32-CAM OV2640)",
        "",
        f"- **Nguồn ảnh:** `{args.src}`",
        f"- **Đầu ra:** `{args.out}` (`images/`, `labels/`, `classes.txt`)",
        f"- **Model:** `{args.weights}` (`conf={args.conf}`, `imgsz={args.imgsz}`, override class theo thư mục: `{not args.keep_pred_class}`)",
        f"- **Tổng cộng:** {total_img} ảnh | Có box: **{total_det}** ({total_det * 100 / total_img:.1f}%) | Bỏ sót (0 box): **{total_miss}** | Đã tự sửa class theo thư mục: **{total_fix}** box",
        "",
        "| Lớp | Tổng ảnh | Có box | Bỏ sót (0 box) | Nhiều box (>1) | Box đã sửa class |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in CLASSES:
        s = stats[name]
        md.append(f"| {name} | {s['total']} | {s['detected']} | {s['missed']} | {s['multi']} | {s['cls_fixed']} |")

    md.append("")
    md.append(f"## Ảnh bị bỏ sót ({len(missed_files)} ảnh — cần vẽ box tay trong X-AnyLabeling)")
    if missed_files:
        md.extend(f"- `{m}`" for m in missed_files)
    else:
        md.append("- Không có!")

    if multi_files:
        md.append("")
        md.append(f"## Ảnh có >1 box ({len(multi_files)} ảnh — nên kiểm tra box dư trong X-AnyLabeling)")
        md.extend(f"- `{m}`" for m in multi_files)

    report_path = args.out / "report.md"
    report_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Done! {total_det}/{total_img} detected, {total_miss} missed. Report: {report_path}")


if __name__ == "__main__":
    main()
