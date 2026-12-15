"""TrashNet Standalone Dataset Capture, Auto-Bounding & Review Server.

Matches the main TrashNet web UI styling (`web/src/styles/{tokens,base}.css`) and reuses
the full device discovery stack (`UDP :5005` + `mDNS _trashnet._tcp` + `/api/v1/devices/heartbeat`
+ `rescan_loop` + `StreamHub`) so ESP32-CAM's IP is detected automatically as soon as it joins Wi-Fi.
Also bridges directly with desktop `xanylabeling.exe` (1-click open + auto JSON sync back).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from api import camera as camera_api
from api import devices as devices_api
from config import Settings
from services import discovery, vision
from services.device_clients import CameraClient, DeviceError, StreamHub
from services.event_bus import EventBus
from services.rescan import rescan, rescan_loop

log = logging.getLogger("collect")

SERVER_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVER_DIR.parent
WEB_DIR = SERVER_DIR / "web"
MODEL_PATH = SERVER_DIR / "models" / "trashnet-det.pt"
FALLBACK_MODEL = REPO_ROOT / "yolo_detect_new" / "weights" / "best.pt"

DATASET_DIR = REPO_ROOT / "data" / "dataset"
RAW_DIR = DATASET_DIR / "raw"
LABELED_DIR = DATASET_DIR / "labeled"
XANY_STAGE_DIR = DATASET_DIR / "xany_stage"

CLASSES = ["Battery", "Electronic", "Glass", "Mask", "Metal", "Paper", "Plastic"]
CLASS_TO_BIN = {0: 2, 1: 2, 2: 3, 3: 3, 4: 3, 5: 1, 6: 4}
BIN_NAMES = {1: "Ngăn 1 · Giấy", 2: "Ngăn 2 · Pin & Điện tử", 3: "Ngăn 3 · Rác khác", 4: "Ngăn 4 · Nhựa"}
NAME_TO_NEW_ID = {n.lower(): i for i, n in enumerate(CLASSES)}


class CollectorContainer:
    """Lightweight Container compatible with `api.devices`, `api.camera`, and `services.rescan`."""

    def __init__(self, http_port: int = 8010) -> None:
        self.http_port = http_port
        self.cfg = Settings()
        self.bus = EventBus()
        self.registry = discovery.Registry(self.cfg, self.bus)
        self.http = httpx.AsyncClient()
        self.cam = CameraClient(self.cfg, self.registry, self.http)
        self.hub = StreamHub(self.registry, self.cfg, self.http)
        self.tasks: list[asyncio.Task] = []
        self._extras: list[Any] = []

        self.model = None
        self.model_name = "loading..."
        self.model_ready = False
        self.flash_on = False
        self.pending: dict[str, tuple[bytes, int, int]] = {}  # token -> (jpeg, w, h)
        self.last_saved: list[Path] = []
        self.xany_exe = shutil.which("xanylabeling") or str(Path.home() / ".local" / "bin" / "xanylabeling.exe")

    def ensure_model(self):
        if self.model is not None:
            return self.model
        os.environ.setdefault("YOLO_OFFLINE", "1")
        os.environ.setdefault("YOLO_AUTOINSTALL", "False")
        from ultralytics import YOLO
        w = MODEL_PATH if MODEL_PATH.exists() else FALLBACK_MODEL
        self.model_name = w.name if w.exists() else "yolo11n.pt"
        self.model = YOLO(str(w) if w.exists() else "yolo11n.pt")
        self.model.predict(np.zeros((480, 640, 3), np.uint8), imgsz=640, verbose=False)
        self.model_ready = True
        log.info("YOLO model ready: %s", self.model_name)
        return self.model

    async def _cam_probe_loop(self) -> None:
        """Keep StreamHub connected and probe camera status as soon as ESP32-CAM comes online."""
        while True:
            url = self.registry.url("cam")
            if url:
                try:
                    st = await self.cam.status()
                    self.flash_on = bool(st.get("flash", False))
                    self.registry.mark_up("cam")
                    self.hub.ensure_running()
                except DeviceError:
                    pass
            await asyncio.sleep(3.0)

    async def start(self, network: bool = True) -> None:
        for d in (LABELED_DIR / "images", LABELED_DIR / "labels", XANY_STAGE_DIR):
            d.mkdir(parents=True, exist_ok=True)
        for folder in (LABELED_DIR, XANY_STAGE_DIR):
            (folder / "classes.txt").write_text("\n".join(CLASSES) + "\n", encoding="utf-8")
        for c in CLASSES:
            (RAW_DIR / c.lower()).mkdir(parents=True, exist_ok=True)

        asyncio.get_running_loop().run_in_executor(None, self.ensure_model)
        if network:
            self._extras.append(await discovery.start_udp(self.registry))
            self._extras.append(await discovery.start_mdns(self.registry, self.http_port))
            self.tasks = [
                asyncio.create_task(rescan_loop(self)),
                asyncio.create_task(self._cam_probe_loop()),
            ]

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await self.hub.stop()
        for extra in self._extras:
            if extra is None:
                continue
            if hasattr(extra, "async_close"):
                await extra.async_close()
            elif hasattr(extra, "close"):
                extra.close()
        await self.http.aclose()


def fallback_contour_box(img: np.ndarray) -> list[dict[str, Any]]:
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (7, 7), 0), 25, 80)
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)), iterations=2)
    cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_score = None, 0.0
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        area = (bw * bh) / float(w * h)
        if area < 0.01 or area > 0.78:
            continue
        cx, cy = (x + bw / 2) / w, (y + bh / 2) / h
        score = area * max(0.2, 1.0 - 0.8 * (abs(cx - 0.5) + abs(cy - 0.5)))
        if score > best_score:
            best_score, best = score, (x / w, y / h, (x + bw) / w, (y + bh) / h)
    if not best:
        return []
    return [{
        "cls_id": 5, "cls_name": "Plastic", "bin_no": 4, "bin_name": BIN_NAMES[4],
        "conf": 0.0, "draft": True,
        "x1": round(best[0], 4), "y1": round(best[1], 4), "x2": round(best[2], 4), "y2": round(best[3], 4),
    }]


def run_auto_predict(ct: CollectorContainer, jpeg_bytes: bytes, conf_thres: float = 0.18) -> dict[str, Any]:
    img = vision.decode_jpeg(jpeg_bytes)
    if img is None:
        raise ValueError("Khung hình JPEG không hợp lệ")
    h, w = img.shape[:2]
    model = ct.ensure_model()
    res = model.predict(img, imgsz=640, conf=conf_thres, iou=0.45, verbose=False)[0]
    model_names = res.names if isinstance(res.names, dict) else {}
    boxes_out: list[dict[str, Any]] = []
    if res.boxes is not None and len(res.boxes) > 0:
        for (x1, y1, x2, y2), cf, raw_cid in zip(
            res.boxes.xyxyn.cpu().tolist(),
            res.boxes.conf.cpu().tolist(),
            [int(c) for c in res.boxes.cls.cpu().tolist()],
        ):
            raw_name = str(model_names.get(raw_cid, "")).lower()
            cid = NAME_TO_NEW_ID.get(raw_name, raw_cid if 0 <= raw_cid < len(CLASSES) else 5)
            bno = CLASS_TO_BIN[cid]
            boxes_out.append({
                "cls_id": cid, "cls_name": CLASSES[cid], "bin_no": bno, "bin_name": BIN_NAMES[bno],
                "conf": round(float(cf), 4), "draft": raw_name in ("bio", "glass"),
                "x1": round(max(0.0, min(1.0, x1)), 4), "y1": round(max(0.0, min(1.0, y1)), 4),
                "x2": round(max(0.0, min(1.0, x2)), 4), "y2": round(max(0.0, min(1.0, y2)), 4),
            })
    if not boxes_out:
        boxes_out = fallback_contour_box(img)

    token = uuid.uuid4().hex[:12]
    if len(ct.pending) > 40:
        ct.pending.pop(next(iter(ct.pending)))
    ct.pending[token] = (jpeg_bytes, w, h)
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    return {
        "token": token, "width": w, "height": h, "model": ct.model_name,
        "image_data_url": f"data:image/jpeg;base64,{b64}", "boxes": boxes_out,
    }


def dataset_counts(ct: CollectorContainer) -> dict[str, Any]:
    raw_counts = {}
    for c in CLASSES:
        d = RAW_DIR / c.lower()
        raw_counts[c] = sum(1 for p in d.iterdir() if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}) if d.exists() else 0
    col_lbl = LABELED_DIR / "labels"
    collected_total = sum(1 for p in col_lbl.iterdir() if p.suffix == ".txt") if col_lbl.exists() else 0
    return {
        "classes": CLASSES,
        "raw_per_class": raw_counts,
        "raw_total": sum(raw_counts.values()),
        "collected_labeled": collected_total,
        "can_undo": bool(ct.last_saved),
    }


class BoxItem(BaseModel):
    cls_id: int
    x1: float
    y1: float
    x2: float
    y2: float


class SaveReq(BaseModel):
    token: str
    was_correct: bool = True
    boxes: list[BoxItem]


class XAnyReq(BaseModel):
    token: str
    boxes: list[BoxItem]


def write_xany_json(json_path: Path, img_name: str, w: int, h: int, boxes: list[BoxItem]) -> None:
    shapes = []
    for b in boxes:
        if not (0 <= b.cls_id < len(CLASSES)):
            continue
        x1, x2 = sorted((b.x1 * w, b.x2 * w))
        y1, y2 = sorted((b.y1 * h, b.y2 * h))
        shapes.append({
            "label": CLASSES[b.cls_id],
            "shape_type": "rectangle",
            "flags": {},
            "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
            "group_id": None,
            "description": None,
            "difficult": False,
            "attributes": {},
        })
    doc = {
        "version": "4.3.3",
        "flags": {},
        "checked": False,
        "shapes": shapes,
        "imagePath": img_name,
        "imageData": None,
        "imageHeight": h,
        "imageWidth": w,
    }
    json_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")


def read_xany_json(json_path: Path, w: int, h: int) -> list[dict[str, Any]]:
    if not json_path.exists():
        return []
    doc = json.loads(json_path.read_text("utf-8"))
    name_to_id = {n.lower(): i for i, n in enumerate(CLASSES)}
    out = []
    for sh in doc.get("shapes", []):
        pts = sh.get("points") or []
        if len(pts) < 2:
            continue
        xs = [float(p[0]) / w for p in pts]
        ys = [float(p[1]) / h for p in pts]
        x1, x2 = max(0.0, min(xs)), min(1.0, max(xs))
        y1, y2 = max(0.0, min(ys)), min(1.0, max(ys))
        if (x2 - x1) < 0.008 or (y2 - y1) < 0.008:
            continue
        cid = name_to_id.get(str(sh.get("label", "")).lower(), 5)
        bno = CLASS_TO_BIN[cid]
        out.append({
            "cls_id": cid, "cls_name": CLASSES[cid], "bin_no": bno, "bin_name": BIN_NAMES[bno],
            "conf": 1.0, "draft": False,
            "x1": round(x1, 4), "y1": round(y1, 4), "x2": round(x2, 4), "y2": round(y2, 4),
        })
    return out


def create_collect_app(http_port: int = 8010, network: bool = True) -> FastAPI:
    ct = CollectorContainer(http_port=http_port)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await ct.start(network=network)
        yield
        await ct.stop()

    app = FastAPI(title="TrashNet Dataset Collector", lifespan=lifespan)
    app.state.tn = ct
    app.include_router(devices_api.router, prefix="/api/v1")
    app.include_router(camera_api.router, prefix="/api/v1")

    if (WEB_DIR / "src").exists():
        app.mount("/src", StaticFiles(directory=WEB_DIR / "src"), name="web_src")

    @app.get("/api/info")
    async def api_info():
        cam_desc = ct.registry.describe("cam")
        return {
            "cam": cam_desc,
            "cam_url": ct.registry.url("cam"),
            "cam_online": cam_desc.get("online", False),
            "stream_live": ct.hub.live,
            "flash_on": ct.flash_on,
            "model": ct.model_name,
            "model_ready": ct.model_ready,
            "xany_available": Path(ct.xany_exe).exists(),
            "counts": dataset_counts(ct),
        }

    @app.post("/api/rescan")
    async def api_rescan():
        devs = await rescan(ct, deep=True)
        return {"ok": True, "cam": devs.get("cam"), "cam_url": ct.registry.url("cam")}

    @app.post("/api/flash")
    async def api_flash(request: Request):
        body = await request.json()
        on = bool(body.get("on", False))
        try:
            res = await ct.cam.flash(on)
            ct.flash_on = bool(res.get("flash", on))
            return {"ok": True, "flash_on": ct.flash_on}
        except DeviceError as exc:
            raise HTTPException(502, str(exc))

    @app.post("/api/capture")
    async def api_capture(conf: float = 0.18):
        if not ct.registry.url("cam"):
            await rescan(ct, deep=False)
        if not ct.registry.url("cam"):
            raise HTTPException(502, "Chưa tìm thấy ESP32-CAM trên Wi-Fi — bấm 'Quét tìm CAM' hoặc nhập IP")
        try:
            # Grab fresh frame from live stream hub if running at SVGA, else direct /capture (NEVER auto-flashes!)
            jpeg = None
            if ct.hub.live and ct.hub.latest:
                frames = await ct.hub.next_frames(1)
                if frames:
                    jpeg = frames[0]
            if not jpeg:
                jpeg = await ct.cam.capture(res="svga", q=10, flash=False, warmup=1)
        except DeviceError as exc:
            raise HTTPException(502, str(exc))
        return await asyncio.get_running_loop().run_in_executor(None, run_auto_predict, ct, jpeg, conf)

    @app.post("/api/upload")
    async def api_upload(file: UploadFile = File(...), conf: float = 0.18):
        raw = await file.read()
        img = vision.decode_jpeg(raw)
        if img is None:
            raise HTTPException(400, "Ảnh tải lên không hợp lệ")
        jpeg = vision.encode_jpeg(img, 92)
        return await asyncio.get_running_loop().run_in_executor(None, run_auto_predict, ct, jpeg, conf)

    @app.post("/api/xany/open")
    async def api_xany_open(body: XAnyReq):
        item = ct.pending.get(body.token)
        if not item:
            raise HTTPException(404, "Chưa có ảnh chụp để mở trong X-AnyLabeling")
        if not Path(ct.xany_exe).exists():
            raise HTTPException(404, f"Không tìm thấy xanylabeling.exe tại {ct.xany_exe}")

        jpeg, w, h = item
        img_path = XANY_STAGE_DIR / f"frame_{body.token}.jpg"
        json_path = XANY_STAGE_DIR / f"frame_{body.token}.json"
        cls_path = XANY_STAGE_DIR / "classes.txt"
        img_path.write_bytes(jpeg)
        write_xany_json(json_path, img_path.name, w, h, body.boxes)

        def run_and_wait() -> list[dict[str, Any]]:
            subprocess.run(
                [ct.xany_exe, "--filename", str(img_path), "--labels", str(cls_path), "--autosave", "--nodata"],
                check=False,
            )
            return read_xany_json(json_path, w, h)

        updated_boxes = await asyncio.get_running_loop().run_in_executor(None, run_and_wait)
        return {"ok": True, "boxes": updated_boxes}

    @app.get("/api/xany/sync/{token}")
    async def api_xany_sync(token: str):
        item = ct.pending.get(token)
        if not item:
            raise HTTPException(404, "Token hết hạn")
        _, w, h = item
        json_path = XANY_STAGE_DIR / f"frame_{token}.json"
        return {"ok": True, "boxes": read_xany_json(json_path, w, h)}

    @app.post("/api/save")
    async def api_save(body: SaveReq):
        item = ct.pending.pop(body.token, None)
        if item is None:
            raise HTTPException(404, "Ảnh này đã lưu hoặc hết hạn — hãy chụp ảnh mới")
        jpeg, _, _ = item
        if not body.boxes:
            raise HTTPException(400, "Cần ít nhất 1 bounding box trước khi lưu")

        lines: list[str] = []
        for b in body.boxes:
            if not (0 <= b.cls_id < len(CLASSES)):
                raise HTTPException(400, f"Class ID không hợp lệ: {b.cls_id}")
            x1, x2 = sorted((max(0.0, min(1.0, b.x1)), max(0.0, min(1.0, b.x2))))
            y1, y2 = sorted((max(0.0, min(1.0, b.y1)), max(0.0, min(1.0, b.y2))))
            bw, bh = x2 - x1, y2 - y1
            if bw < 0.008 or bh < 0.008:
                continue
            lines.append(f"{b.cls_id} {x1 + bw / 2:.6f} {y1 + bh / 2:.6f} {bw:.6f} {bh:.6f}")
        if not lines:
            raise HTTPException(400, "Bounding box quá nhỏ")

        primary_cls = CLASSES[body.boxes[0].cls_id].lower()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        stem = f"esp_{primary_cls}_{ts}"

        col_img = LABELED_DIR / "images" / f"{stem}.jpg"
        col_lbl = LABELED_DIR / "labels" / f"{stem}.txt"
        raw_img = RAW_DIR / primary_cls / f"{stem}.jpg"
        col_img.write_bytes(jpeg)
        col_lbl.write_text("\n".join(lines) + "\n", encoding="utf-8")
        raw_img.write_bytes(jpeg)

        # Clean up temporary xany stage files if present
        for ext in (".jpg", ".json"):
            p = XANY_STAGE_DIR / f"frame_{body.token}{ext}"
            if p.exists():
                p.unlink()

        ct.last_saved = [col_img, col_lbl, raw_img]
        return {"ok": True, "saved_as": stem, "counts": dataset_counts(ct)}

    @app.post("/api/undo")
    async def api_undo():
        if not ct.last_saved:
            raise HTTPException(400, "Không có ảnh vừa lưu để hoàn tác")
        removed = []
        for p in ct.last_saved:
            if p.exists():
                p.unlink()
                removed.append(p.name)
        ct.last_saved = []
        return {"ok": True, "removed": removed, "counts": dataset_counts(ct)}

    def _safe_raw_path(folder: str, filename: str) -> tuple[int, Path]:
        fld = folder.lower().strip()
        name_to_id = {c.lower(): i for i, c in enumerate(CLASSES)}
        if fld not in name_to_id:
            raise HTTPException(400, "Thư mục lớp không hợp lệ")
        fname = Path(filename).name
        if fname != filename or ".." in filename:
            raise HTTPException(400, "Tên file không hợp lệ")
        path = RAW_DIR / fld / fname
        if not path.is_file():
            raise HTTPException(404, "Không tìm thấy file ảnh")
        return name_to_id[fld], path

    def _find_existing_label(stem: str) -> tuple[Path | None, str]:
        p = LABELED_DIR / "labels" / f"{stem}.txt"
        return (p, "labeled") if p.is_file() else (None, "")

    def _read_yolo_txt(txt_path: Path) -> list[dict[str, Any]]:
        out = []
        for line in txt_path.read_text("utf-8").splitlines():
            parts = line.strip().split()
            if len(parts) != 5:
                continue
            cid = int(parts[0])
            if not (0 <= cid < len(CLASSES)):
                continue
            xc, yc, bw, bh = map(float, parts[1:])
            bno = CLASS_TO_BIN[cid]
            out.append({
                "cls_id": cid, "cls_name": CLASSES[cid], "bin_no": bno, "bin_name": BIN_NAMES[bno],
                "conf": 1.0, "draft": False,
                "x1": round(max(0.0, xc - bw / 2), 4), "y1": round(max(0.0, yc - bh / 2), 4),
                "x2": round(min(1.0, xc + bw / 2), 4), "y2": round(min(1.0, yc + bh / 2), 4),
            })
        return out

    @app.get("/api/raw/list")
    async def api_raw_list(cls: str = "all"):
        target = cls.lower().strip()
        folders = [c.lower() for c in CLASSES] if target in ("", "all") else [target]
        items = []
        for fld in folders:
            d = RAW_DIR / fld
            if not d.exists():
                continue
            cid = next((i for i, c in enumerate(CLASSES) if c.lower() == fld), -1)
            if cid < 0:
                continue
            for p in d.iterdir():
                if not (p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}):
                    continue
                lbl_path, lbl_src = _find_existing_label(p.stem)
                st_info = p.stat()
                items.append({
                    "cls_id": cid,
                    "cls_name": CLASSES[cid],
                    "folder": fld,
                    "name": p.name,
                    "size_kb": round(st_info.st_size / 1024, 1),
                    "mtime": st_info.st_mtime,
                    "labeled": lbl_path is not None,
                    "label_src": lbl_src,
                    "url": f"/api/raw/img/{fld}/{p.name}",
                })
        items.sort(key=lambda x: x["mtime"], reverse=True)
        return {"items": items, "total": len(items), "counts": dataset_counts(ct)}

    @app.get("/api/raw/img/{folder}/{filename}")
    async def api_raw_img(folder: str, filename: str):
        _, path = _safe_raw_path(folder, filename)
        media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        return Response(path.read_bytes(), media_type=media, headers={"Cache-Control": "public, max-age=300"})

    @app.post("/api/raw/open")
    async def api_raw_open(request: Request):
        body = await request.json()
        _, path = _safe_raw_path(str(body.get("folder", "")), str(body.get("filename", "")))
        jpeg = path.read_bytes()
        img = vision.decode_jpeg(jpeg)
        if img is None:
            raise HTTPException(400, "File ảnh bị lỗi")
        h, w = img.shape[:2]
        lbl_path, _ = _find_existing_label(path.stem)
        if lbl_path:
            boxes = _read_yolo_txt(lbl_path)
            token = uuid.uuid4().hex[:12]
            ct.pending[token] = (jpeg, w, h)
            b64 = base64.b64encode(jpeg).decode("ascii")
            return {
                "token": token, "width": w, "height": h, "model": ct.model_name,
                "image_data_url": f"data:image/jpeg;base64,{b64}", "boxes": boxes,
                "source_name": path.name,
            }
        res = await asyncio.get_running_loop().run_in_executor(None, run_auto_predict, ct, jpeg, 0.18)
        res["source_name"] = path.name
        return res

    @app.delete("/api/raw/{folder}/{filename}")
    async def api_raw_delete(folder: str, filename: str):
        _, path = _safe_raw_path(folder, filename)
        stem = path.stem
        path.unlink()
        for d in (LABELED_DIR / "images", LABELED_DIR / "labels"):
            for ext in (".jpg", ".jpeg", ".png", ".txt", ".json"):
                fp = d / f"{stem}{ext}"
                if fp.is_file():
                    fp.unlink()
        return {"ok": True, "deleted": filename, "counts": dataset_counts(ct)}

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return Response(COLLECT_HTML, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    return app


COLLECT_HTML = r"""<!doctype html>
<html lang="vi" data-theme="light">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TrashNet Studio · Dataset Collector</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Space+Grotesk:wght@400;500;600;700&display=swap" media="print" onload="this.media='all'">
  <noscript><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Space+Grotesk:wght@400;500;600;700&display=swap"></noscript>
  <style>
    :root {
      --font-head: 'Archivo', system-ui, -apple-system, sans-serif;
      --font-body: 'Space Grotesk', system-ui, -apple-system, sans-serif;
      --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, monospace;

      --radius-xs: 3px;
      --radius-sm: 5px;
      --radius: 6px;
      --ease: cubic-bezier(0.2, 0.8, 0.2, 1);

      /* Light-First Studio Theme — 2-Color System: Primary (Eco Teal #0F766E) + Secondary (Slate #1E293B) */
      --bg: #F6F7F9;
      --surface: #FFFFFF;
      --surface-2: #F0F2F5;
      --surface-hover: #E8ECF1;
      --line: #E0E5EC;
      --line-strong: #C5CDD9;
      --text: #111827;
      --text-2: #475569;
      --muted: #526071;

      /* Primary & Secondary Brand Tokens */
      --primary: #0F766E;
      --primary-hover: #115E59;
      --primary-fg: #FFFFFF;
      --primary-soft: rgba(15, 118, 110, 0.09);

      --secondary: #1E293B;
      --secondary-hover: #0F172A;
      --secondary-fg: #FFFFFF;
      --secondary-soft: rgba(30, 41, 59, 0.07);

      /* Semantic Status (minimal, state-only) */
      --ok: #0F766E;
      --ok-soft: rgba(15, 118, 110, 0.10);
      --warn: #B45309;
      --warn-bg: #FEF3C7;
      --warn-soft: rgba(180, 83, 9, 0.12);
      --bad: #DC2626;
      --bad-soft: rgba(220, 38, 38, 0.08);
      --ring: #0F766E;
      --scrim: rgba(15, 23, 42, 0.78);
    }

    html[data-theme="dark"] {
      --bg: #0B0E12;
      --surface: #12161D;
      --surface-2: #191F29;
      --surface-hover: #212936;
      --line: #242C3A;
      --line-strong: #364154;
      --text: #F1F5F9;
      --text-2: #94A3B8;
      --muted: #8B99AF;

      --primary: #14B8A6;
      --primary-hover: #0D9488;
      --primary-fg: #042F2E;
      --primary-soft: rgba(20, 184, 166, 0.14);

      --secondary: #E2E8F0;
      --secondary-hover: #F8FAFC;
      --secondary-fg: #0F172A;
      --secondary-soft: rgba(226, 232, 240, 0.10);

      --ok: #14B8A6;
      --ok-soft: rgba(20, 184, 166, 0.14);
      --warn: #F59E0B;
      --warn-bg: rgba(245, 158, 11, 0.18);
      --warn-soft: rgba(245, 158, 11, 0.16);
      --bad: #F87171;
      --bad-soft: rgba(248, 113, 113, 0.14);
      --ring: #14B8A6;
      --scrim: rgba(11, 14, 18, 0.82);
    }

    *, *::before, *::after { box-sizing: border-box; }
    html, body { margin: 0; padding: 0; min-height: 100%; background: var(--bg); color: var(--text); font-family: var(--font-body); font-size: 14px; line-height: 1.45; -webkit-font-smoothing: antialiased; }
    button, input, select { font-family: inherit; font-size: inherit; color: inherit; }
    button { cursor: pointer; }
    button:disabled { opacity: 0.42; cursor: not-allowed; }
    :focus-visible { outline: 2px solid var(--ring); outline-offset: 2px; }

    .mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
    .svg-ic { width: 16px; height: 16px; flex-shrink: 0; display: inline-block; vertical-align: middle; }
    .svg-ic.sm { width: 14px; height: 14px; }
    .svg-ic.lg { width: 18px; height: 18px; }

    /* Top Studio Header */
    .studio-header {
      position: sticky; top: 0; z-index: 40;
      background: color-mix(in srgb, var(--bg) 88%, transparent);
      backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--line);
    }
    .header-inner {
      max-width: 1440px; margin: 0 auto; padding: 10px 20px;
      display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    }
    .brand-group { display: flex; align-items: center; gap: 12px; }
    .brand-mark {
      width: 30px; height: 30px; border-radius: var(--radius-sm);
      background: var(--primary); color: var(--primary-fg);
      display: grid; place-items: center; flex-shrink: 0;
    }
    .brand-text { display: flex; flex-direction: column; line-height: 1.15; }
    .brand-name { font-family: var(--font-head); font-weight: 700; font-size: 15px; letter-spacing: -0.02em; color: var(--secondary); }
    .brand-sub { font-size: 10.5px; color: var(--muted); letter-spacing: 0.05em; text-transform: uppercase; font-weight: 600; }

    /* Segmented View Switcher */
    .seg-nav {
      display: inline-flex; padding: 2px; border-radius: var(--radius-sm);
      background: var(--surface-2); border: 1px solid var(--line); gap: 2px;
    }
    .seg-btn {
      display: inline-flex; align-items: center; gap: 7px;
      padding: 5px 12px; border-radius: var(--radius-xs); border: 0; background: transparent;
      color: var(--text-2); font-weight: 500; font-size: 13px;
      transition: background 140ms var(--ease), color 140ms var(--ease);
    }
    .seg-btn:hover { color: var(--text); }
    .seg-btn.on { background: var(--surface); color: var(--primary); box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06), inset 0 0 0 1px var(--line); font-weight: 600; }
    .seg-count {
      font-family: var(--font-mono); font-size: 11px; padding: 1px 5px;
      border-radius: var(--radius-xs); background: var(--surface-2); color: var(--text-2); border: 1px solid var(--line);
    }
    .seg-btn.on .seg-count { background: var(--primary-soft); color: var(--primary); border-color: color-mix(in srgb, var(--primary) 25%, transparent); }

    /* Header Actions */
    .header-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .status-pill {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 5px 9px; border-radius: var(--radius-sm); font-size: 12px;
      background: var(--surface); border: 1px solid var(--line); color: var(--text-2);
      white-space: nowrap;
    }
    .status-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); flex-shrink: 0; }
    .status-dot.ok { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
    .status-dot.warn { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }

    /* Unified Button System (sharp sm radius) */
    .btn {
      display: inline-flex; align-items: center; justify-content: center; gap: 7px;
      min-height: 34px; padding: 0 12px; border-radius: var(--radius-sm);
      border: 1px solid var(--line); background: var(--surface); color: var(--text);
      font-size: 13px; font-weight: 500; white-space: nowrap;
      transition: transform 110ms var(--ease), background 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease);
    }
    .btn:hover:not(:disabled) { background: var(--surface-2); border-color: var(--line-strong); }
    .btn:active:not(:disabled) { transform: scale(0.985); }
    .btn.icon-only { width: 34px; padding: 0; }
    .btn.cta { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); font-weight: 600; }
    .btn.cta:hover:not(:disabled) { background: var(--primary-hover); border-color: var(--primary-hover); }
    .btn.cta kbd { background: rgba(255,255,255,0.16); color: var(--primary-fg); border-color: rgba(255,255,255,0.22); }
    .btn.ok { background: var(--secondary); color: var(--secondary-fg); border-color: var(--secondary); font-weight: 600; }
    .btn.ok:hover:not(:disabled) { background: var(--secondary-hover); border-color: var(--secondary-hover); }
    .btn.warn { background: var(--warn); color: #FFFFFF; border-color: var(--warn); font-weight: 600; }
    .btn.warn:hover:not(:disabled) { filter: brightness(1.06); }
    .btn.danger { color: var(--bad); border-color: var(--line); background: var(--surface); }
    .btn.danger:hover:not(:disabled) { background: var(--bad-soft); border-color: var(--bad); }
    .btn.flash-on { background: var(--warn-bg); color: var(--warn); border-color: var(--warn); font-weight: 600; }
    .btn.block { width: 100%; min-height: 40px; font-size: 13.5px; border-radius: var(--radius-sm); }
    .btn.sm { min-height: 29px; padding: 0 9px; font-size: 12px; border-radius: var(--radius-xs); }

    /* Main Container — Equal Left/Right Edges */
    .studio-main { max-width: 1440px; margin: 0 auto; padding: 16px 20px 32px; }

    /* Dataset Telemetry Strip */
    .telemetry-strip {
      display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
      padding: 8px 10px; margin-bottom: 16px;
      background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
    }
    .tele-total {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 4px 10px; border-radius: var(--radius-sm);
      background: var(--surface-2); font-size: 12px; color: var(--text-2);
    }
    .tele-total b { color: var(--text); font-family: var(--font-mono); font-weight: 600; }
    .tele-divider { width: 1px; height: 18px; background: var(--line); margin: 0 4px; }
    .tele-chip {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 4px 10px; border-radius: var(--radius-sm); border: 1px solid transparent;
      background: transparent; color: var(--text-2); font-size: 12px;
      transition: background 130ms var(--ease), border-color 130ms var(--ease), color 130ms var(--ease);
    }
    .tele-chip:hover { background: var(--surface-2); border-color: var(--line); color: var(--text); }
    .tele-chip b { color: var(--text); font-family: var(--font-mono); }
    .swatch { width: 8px; height: 8px; border-radius: 2px; flex-shrink: 0; display: inline-block; }

    /* Workspace 2-Column Grid */
    .workspace { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(340px, 410px); gap: 16px; align-items: start; }
    @media (max-width: 1024px) { .workspace { grid-template-columns: 1fr; } }

    /* Viewport Stage */
    .stage-card {
      background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
      overflow: hidden; display: flex; flex-direction: column;
    }
    .stage-wrap {
      position: relative; background: #0F172A; aspect-ratio: 4/3; width: 100%; overflow: hidden;
    }
    .stage-wrap img, .stage-wrap canvas { width: 100%; height: 100%; object-fit: contain; display: block; }
    #cv { display: none; cursor: crosshair; }
    /* Precision Viewfinder Corner Brackets */
    .vf-corner { position: absolute; width: 12px; height: 12px; pointer-events: none; border-color: rgba(255,255,255,0.34); border-style: solid; z-index: 2; }
    .vf-tl { top: 10px; left: 10px; border-width: 1.5px 0 0 1.5px; }
    .vf-tr { top: 10px; right: 10px; border-width: 1.5px 1.5px 0 0; }
    .vf-bl { bottom: 10px; left: 10px; border-width: 0 0 1.5px 1.5px; }
    .vf-br { bottom: 10px; right: 10px; border-width: 0 1.5px 1.5px 0; }
    .stage-badge {
      position: absolute; top: 10px; left: 28px; z-index: 3;
      display: inline-flex; align-items: center; gap: 7px;
      padding: 4px 10px; border-radius: var(--radius-xs); font-size: 12px; font-weight: 500;
      background: var(--scrim); color: #F8FAFC; border: 1px solid rgba(255,255,255,0.14);
      backdrop-filter: blur(8px); pointer-events: none;
    }
    .stage-badge .live-pulse { width: 6px; height: 6px; border-radius: 50%; background: var(--ok); }
    .stage-badge.captured .live-pulse { background: var(--warn); }

    /* Shortcut & Manual IP Footer under Viewport */
    .stage-footer {
      padding: 10px 14px; border-top: 1px solid var(--line);
      display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
      background: var(--surface);
    }
    .kbd-list { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 12px; color: var(--muted); }
    .kbd-item { display: inline-flex; align-items: center; gap: 4px; }
    kbd {
      font-family: var(--font-mono); font-size: 11px; font-weight: 500;
      padding: 1px 5px; border-radius: var(--radius-xs);
      background: var(--surface-2); color: var(--text); border: 1px solid var(--line-strong);
    }
    .ip-details { position: relative; }
    .ip-details summary {
      list-style: none; display: inline-flex; align-items: center; gap: 5px;
      font-size: 12px; color: var(--text-2); cursor: pointer; padding: 4px 8px;
      border-radius: var(--radius-sm); border: 1px solid transparent;
    }
    .ip-details summary::-webkit-details-marker { display: none; }
    .ip-details summary:hover { background: var(--surface-2); color: var(--text); }
    .ip-pop {
      margin-top: 8px; display: flex; gap: 6px; align-items: center;
    }
    .input {
      min-height: 32px; padding: 0 10px; border-radius: var(--radius-sm);
      border: 1px solid var(--line-strong); background: var(--bg); color: var(--text);
      font-size: 13px;
    }
    .input::placeholder { color: var(--muted); }

    /* Inspector Right Column */
    .inspector { display: flex; flex-direction: column; gap: 12px; }
    .card {
      background: var(--surface); border: 1px solid var(--line);
      border-radius: var(--radius); padding: 14px;
    }
    .card-head {
      display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px;
    }
    .card-title {
      font-family: var(--font-head); font-size: 12px; font-weight: 600;
      text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-2); margin: 0;
    }

    /* Prediction Readout */
    .pred-readout {
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      padding: 12px; border-radius: var(--radius);
      background: var(--surface-2); border: 1px solid var(--line);
      margin-top: 10px;
    }
    .pred-title { font-family: var(--font-head); font-size: 20px; font-weight: 700; letter-spacing: -0.02em; line-height: 1.2; }
    .pred-sub { font-size: 12px; color: var(--text-2); margin-top: 2px; }
    .pred-pct {
      font-family: var(--font-mono); font-size: 22px; font-weight: 600;
      letter-spacing: -0.03em; color: var(--text);
    }

    /* Detected Boxes List */
    .box-list { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; }
    .box-row {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      padding: 7px 10px; border-radius: var(--radius-sm);
      background: var(--bg); border: 1px solid var(--line);
      font-size: 13px; cursor: pointer;
      transition: border-color 120ms var(--ease), background 120ms var(--ease);
    }
    .box-row:hover { border-color: var(--line-strong); }
    .box-row.sel { border-color: var(--ok); background: var(--ok-soft); }
    .box-row-left { display: flex; align-items: center; gap: 8px; }
    .box-row-meta { font-size: 11.5px; color: var(--text-2); font-family: var(--font-mono); }

    /* 7-Class Selector Grid */
    .cls-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
    .cls-btn {
      display: flex; align-items: center; justify-content: space-between; gap: 6px;
      padding: 8px 10px; border-radius: var(--radius-sm);
      border: 1px solid var(--line); background: var(--bg); color: var(--text);
      font-size: 13px; text-align: left;
      transition: background 120ms var(--ease), border-color 120ms var(--ease), transform 100ms var(--ease);
    }
    .cls-btn:hover { background: var(--surface-2); border-color: var(--line-strong); }
    .cls-btn:active { transform: scale(0.98); }
    .cls-btn.on { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); font-weight: 600; }
    .cls-btn.on .cls-bin { color: color-mix(in srgb, var(--primary-fg) 76%, transparent); }
    .cls-btn.on kbd { background: rgba(255,255,255,0.18); color: var(--primary-fg); border-color: transparent; }
    .cls-left { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
    .cls-bin { font-size: 11px; color: var(--muted); white-space: nowrap; }

    .tool-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-top: 8px; }

    /* TAB 2: RAW GALLERY */
    .gallery-head {
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      flex-wrap: wrap; margin-bottom: 12px;
    }
    .gallery-title { font-family: var(--font-head); font-size: 18px; font-weight: 700; letter-spacing: -0.02em; margin: 0; }
    .gallery-controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .search-box {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 0 10px; min-height: 34px; border-radius: var(--radius-sm);
      background: var(--surface); border: 1px solid var(--line);
    }
    .search-box input { border: 0; background: transparent; outline: none; width: 190px; font-size: 13px; }
    .filter-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 16px; }
    .filter-btn {
      display: inline-flex; align-items: center; gap: 6px;
      min-height: 30px; padding: 0 10px; border-radius: var(--radius-sm);
      border: 1px solid var(--line); background: var(--surface); color: var(--text-2);
      font-size: 12.5px; font-weight: 500;
      transition: background 130ms var(--ease), color 130ms var(--ease), border-color 130ms var(--ease);
    }
    .filter-btn:hover { border-color: var(--line-strong); color: var(--text); }
    .filter-btn.on { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); font-weight: 600; }

    .raw-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }
    .raw-card {
      background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
      overflow: hidden; display: flex; flex-direction: column;
      transition: transform 180ms var(--ease), border-color 180ms var(--ease);
    }
    .raw-card:hover { transform: translateY(-2px); border-color: var(--line-strong); }
    .raw-thumb { position: relative; aspect-ratio: 4/3; overflow: hidden; background: #030406; cursor: pointer; }
    .raw-thumb img {
      width: 100%; height: 100%; object-fit: cover; display: block;
      transition: transform 240ms var(--ease);
    }
    .raw-card:hover .raw-thumb img { transform: scale(1.025); }
    .raw-meta { padding: 10px; display: flex; flex-direction: column; gap: 6px; }
    .raw-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 12px; }
    .raw-cls { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; color: var(--text); }
    .tag-labeled { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; font-weight: 600; color: var(--ok); }
    .tag-unlabeled { font-size: 11px; color: var(--muted); }
    .raw-name { font-family: var(--font-mono); font-size: 11px; color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .raw-actions { display: grid; grid-template-columns: 1fr auto; gap: 6px; margin-top: 2px; }
    .empty-state {
      grid-column: 1 / -1; padding: 48px 20px; text-align: center;
      color: var(--muted); border: 1px dashed var(--line-strong); border-radius: var(--radius);
      background: var(--surface);
    }

    /* Toast Notification */
    .toast {
      position: fixed; right: 20px; bottom: 20px; z-index: 60;
      max-width: 420px; padding: 10px 14px; border-radius: var(--radius-sm);
      background: var(--secondary); color: var(--secondary-fg);
      font-size: 13px; font-weight: 500; box-shadow: 0 8px 24px rgba(15,23,42,0.18);
      display: none; align-items: center; gap: 8px;
    }

    @media (max-width: 680px) {
      .header-inner { padding: 10px 12px; }
      .studio-main { padding: 12px 12px 28px; }
      .cls-grid { grid-template-columns: 1fr 1fr; }
      .kbd-list { display: none; }
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { transition-duration: 0.01ms !important; animation-duration: 0.01ms !important; }
    }
  </style>
</head>
<body>
  <header class="studio-header">
    <div class="header-inner">
      <div class="brand-group">
        <div class="brand-mark" aria-hidden="true">
          <svg class="svg-ic lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="3" width="7" height="7" rx="1.5"/>
            <rect x="14" y="3" width="7" height="7" rx="1.5"/>
            <rect x="3" y="14" width="7" height="7" rx="1.5"/>
            <path d="M14 17.5h7M17.5 14v7"/>
          </svg>
        </div>
        <div class="brand-text">
          <span class="brand-name">TrashNet Studio</span>
          <span class="brand-sub">Dataset Collector</span>
        </div>

        <nav class="seg-nav" aria-label="Chế độ làm việc" style="margin-left:8px">
          <button type="button" class="seg-btn on" id="navCollect">
            <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/>
              <circle cx="12" cy="13" r="4"/>
            </svg>
            <span>Thu thập</span>
          </button>
          <button type="button" class="seg-btn" id="navRaw">
            <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="3" width="7" height="7" rx="1"/>
              <rect x="14" y="3" width="7" height="7" rx="1"/>
              <rect x="14" y="14" width="7" height="7" rx="1"/>
              <rect x="3" y="14" width="7" height="7" rx="1"/>
            </svg>
            <span>Kho ảnh Raw</span>
            <span class="seg-count" id="navRawCount">0</span>
          </button>
        </nav>
      </div>

      <div class="header-actions">
        <span class="status-pill" title="Trạng thái kết nối ESP32-CAM">
          <span class="status-dot" id="camDot"></span>
          <span class="mono" id="camLabel">CAM: Đang dò…</span>
        </span>
        <span class="status-pill" title="Mô hình YOLO hiện tại">
          <span class="status-dot" id="mdlDot"></span>
          <span class="mono" id="mdlLabel">YOLO: …</span>
        </span>

        <button type="button" class="btn" id="rescanBtn" title="Quét lại mạng LAN & mDNS tìm ESP32-CAM">
          <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
            <polyline points="21 3 21 9 15 9"/>
          </svg>
          <span>Quét CAM</span>
        </button>

        <button type="button" class="btn" id="flashBtn" aria-pressed="false">
          <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>
          </svg>
          <span id="flashText">Flash: Tắt</span>
        </button>

        <label class="btn" style="cursor:pointer">
          <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
            <polyline points="17 8 12 3 7 8"/>
            <line x1="12" y1="3" x2="12" y2="15"/>
          </svg>
          <span>Tải ảnh</span>
          <input type="file" id="fileIn" accept="image/*" hidden>
        </label>

        <button type="button" class="btn icon-only" id="themeBtn" aria-label="Đổi giao diện Sáng/Tối" title="Đổi giao diện Sáng / Tối">
          <svg id="themeSun" class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="4"/>
            <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
          </svg>
          <svg id="themeMoon" class="svg-ic sm" style="display:none" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>
          </svg>
        </button>
      </div>
    </div>
  </header>

  <main class="studio-main">
    <!-- TAB 1: LIVE CAPTURE & AUTO-LABEL -->
    <section id="tabCollect">
      <div class="telemetry-strip" id="countsStrip"></div>

      <div class="workspace">
        <!-- Left: Camera / Canvas Stage -->
        <div class="stage-card">
          <div class="stage-wrap" id="stageWrap">
            <span class="vf-corner vf-tl"></span>
            <span class="vf-corner vf-tr"></span>
            <span class="vf-corner vf-bl"></span>
            <span class="vf-corner vf-br"></span>
            <img id="liveStream" src="/api/v1/camera/stream" alt="ESP32-CAM Live Stream">
            <canvas id="cv" width="800" height="600"></canvas>
            <div class="stage-badge" id="stageBadge">
              <span class="live-pulse"></span>
              <span id="stageBadgeText">LIVE · Đặt rác lên khay rồi bấm Space</span>
            </div>
          </div>

          <div class="stage-footer">
            <div class="kbd-list">
              <span class="kbd-item"><kbd>Space</kbd> Chụp</span>
              <span class="kbd-item"><kbd>Enter</kbd> Lưu</span>
              <span class="kbd-item"><kbd>1–7</kbd> Lớp</span>
              <span class="kbd-item"><kbd>R</kbd> Vẽ box</span>
              <span class="kbd-item"><kbd>X</kbd> X-AnyLabeling</span>
              <span class="kbd-item"><kbd>Del</kbd> Xóa</span>
              <span class="kbd-item"><kbd>Esc</kbd> Về Live</span>
            </div>

            <details class="ip-details">
              <summary>
                <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <circle cx="12" cy="12" r="3"/>
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>
                </svg>
                <span>IP CAM thủ công</span>
              </summary>
              <div class="ip-pop">
                <input type="text" class="input mono" id="manualIp" aria-label="Địa chỉ IP ESP32-CAM thủ công" placeholder="192.168.1.15" style="width:165px">
                <button type="button" class="btn sm cta" id="saveIpBtn">Áp dụng</button>
              </div>
            </details>
          </div>
        </div>

        <!-- Right: Inspector & Controls -->
        <aside class="inspector">
          <div class="card">
            <button type="button" id="capBtn" class="btn cta block">
              <svg class="svg-ic lg" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <circle cx="12" cy="12" r="9"/>
                <circle cx="12" cy="12" r="3"/>
              </svg>
              <span>Chụp &amp; Tự dự đoán</span>
              <kbd style="margin-left:auto">Space</kbd>
            </button>

            <div id="backLiveRow" style="display:none;margin-top:8px">
              <button type="button" id="backLiveBtn" class="btn block" style="min-height:36px">
                <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <line x1="19" y1="12" x2="5" y2="12"/>
                  <polyline points="12 19 5 12 12 5"/>
                </svg>
                <span>Bỏ ảnh này / Về Live</span>
              </button>
            </div>

            <div class="pred-readout">
              <div>
                <div class="pred-title" id="predName">Đang xem Live</div>
                <div class="pred-sub" id="predBin">Bấm Chụp để YOLO tự đóng khung &amp; đoán</div>
              </div>
              <div class="pred-pct" id="predPct"></div>
            </div>

            <div class="box-list" id="boxList"></div>

            <div style="display:flex;flex-direction:column;gap:8px;margin-top:12px">
              <button type="button" id="saveOkBtn" class="btn ok block" disabled>
                <svg class="svg-ic lg" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="20 6 9 17 4 12"/>
                </svg>
                <span>Đoán ĐÚNG — Lưu Dataset</span>
              </button>
              <button type="button" id="saveFixBtn" class="btn warn block" disabled style="display:none">
                <svg class="svg-ic lg" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>
                  <polyline points="17 21 17 13 7 13 7 21"/>
                  <polyline points="7 3 7 8 15 8"/>
                </svg>
                <span>Lưu bản ĐÃ SỬA</span>
              </button>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <h2 class="card-title">Chỉnh nhãn &amp; Khung</h2>
              <button type="button" id="drawModeBtn" class="btn sm">
                <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="3" y="3" width="18" height="18" rx="2" stroke-dasharray="4 3"/>
                  <line x1="12" y1="8" x2="12" y2="16"/>
                  <line x1="8" y1="12" x2="16" y2="12"/>
                </svg>
                <span>Vẽ box (R)</span>
              </button>
            </div>

            <div class="cls-grid" id="clsGrid"></div>

            <button type="button" id="xanyBtn" class="btn block" disabled style="margin-top:10px;min-height:36px">
              <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <circle cx="12" cy="12" r="10"/>
                <line x1="22" y1="12" x2="18" y2="12"/>
                <line x1="6" y1="12" x2="2" y2="12"/>
                <line x1="12" y1="6" x2="12" y2="2"/>
                <line x1="12" y1="22" x2="12" y2="18"/>
              </svg>
              <span>Mở X-AnyLabeling (X)</span>
            </button>

            <div class="tool-grid">
              <button type="button" id="delBoxBtn" class="btn danger" disabled>
                <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="3 6 5 6 21 6"/>
                  <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
                  <path d="M10 11v6M14 11v6"/>
                </svg>
                <span>Xóa box</span>
              </button>
              <button type="button" id="undoBtn" class="btn" disabled>
                <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="9 14 4 9 9 4"/>
                  <path d="M20 20v-7a4 4 0 0 0-4-4H4"/>
                </svg>
                <span>Hoàn tác</span>
              </button>
            </div>
          </div>
        </aside>
      </div>
    </section>

    <!-- TAB 2: RAW DATASET GALLERY BY CLASS -->
    <section id="tabRaw" style="display:none">
      <div class="gallery-head">
        <div>
          <h1 class="gallery-title">Kho ảnh Raw</h1>
          <div style="font-size:12.5px;color:var(--muted)" class="mono">data/dataset/raw</div>
        </div>
        <div class="gallery-controls">
          <div class="search-box">
            <svg class="svg-ic sm" aria-hidden="true" style="color:var(--muted)" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="11" cy="11" r="8"/>
              <line x1="21" y1="21" x2="16.65" y2="16.65"/>
            </svg>
            <input type="search" id="rawSearch" aria-label="Tìm ảnh raw theo tên file" placeholder="Tìm theo tên file…">
          </div>
          <button type="button" class="btn" id="refreshRawBtn">
            <svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="23 4 23 10 17 10"/>
              <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
            </svg>
            <span>Tải lại</span>
          </button>
        </div>
      </div>

      <div class="filter-bar" id="rawFilterBar"></div>
      <div class="raw-grid" id="rawGrid"></div>
    </section>
  </main>

  <div class="toast" id="toast" role="status" aria-live="polite"></div>

  <script>
    const CLASSES = ["Battery","Electronic","Glass","Mask","Metal","Paper","Plastic"];
    // Zero violet/purple — high-contrast technical palette
    const COLORS  = ["#06B6D4","#0284C7","#14B8A6","#E11D48","#D97706","#2563EB","#10B981"];
    const BINS    = {0:"Ngăn 2",1:"Ngăn 2",2:"Ngăn 3",3:"Ngăn 3",4:"Ngăn 3",5:"Ngăn 1",6:"Ngăn 4"};

    const ICON_CHECK = '<svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
    const ICON_EDIT  = '<svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>';
    const ICON_TRASH = '<svg class="svg-ic sm" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>';

    const $ = id => document.getElementById(id);
    const cv = $('cv'), ctx = cv.getContext('2d');
    let imgObj = null, token = null, boxes = [], selIdx = -1, edited = false, activeCls = 6;
    let flashOn = false, drawForce = false, drag = null, cursor = null, toastTimer = null;
    let activeTab = 'collect', rawFilter = 'all', latestCounts = null, rawItemsCache = [];

    // Theme toggle synced with main server via tn_theme
    function applyTheme(t){
      document.documentElement.setAttribute('data-theme', t);
      $('themeSun').style.display = t === 'dark' ? 'block' : 'none';
      $('themeMoon').style.display = t === 'light' ? 'block' : 'none';
      try{ localStorage.setItem('tn_theme', t); }catch(e){}
    }
    applyTheme((() => { try{ return localStorage.getItem('tn_theme') || 'light'; }catch(e){ return 'light'; } })());
    $('themeBtn').onclick = () => applyTheme(document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light');

    function notify(msg){
      const t = $('toast'); t.textContent = msg; t.style.display = 'flex';
      clearTimeout(toastTimer); toastTimer = setTimeout(() => t.style.display = 'none', 3400);
    }

    function switchTab(tab){
      activeTab = tab;
      $('tabCollect').style.display = tab === 'collect' ? 'block' : 'none';
      $('tabRaw').style.display = tab === 'raw' ? 'block' : 'none';
      $('navCollect').classList.toggle('on', tab === 'collect');
      $('navRaw').classList.toggle('on', tab === 'raw');
      if(tab === 'raw') loadRawGallery(rawFilter);
    }
    $('navCollect').onclick = () => switchTab('collect');
    $('navRaw').onclick = () => switchTab('raw');

    function renderCounts(c){
      if(!c) return;
      latestCounts = c;
      $('navRawCount').textContent = c.raw_total;
      let h = `<span class="tele-total">Đã gán <b>${c.collected_labeled}</b></span>` +
              `<span class="tele-total">Tổng raw <b>${c.raw_total}</b></span>` +
              `<span class="tele-divider"></span>`;
      CLASSES.forEach((k, i) => {
        h += `<button type="button" class="tele-chip" onclick="openRawClass('${k.toLowerCase()}')">` +
             `<span class="swatch" style="background:${COLORS[i]}"></span>` +
             `<span>${k}</span><b>${c.raw_per_class[k]||0}</b></button>`;
      });
      $('countsStrip').innerHTML = h;
      $('undoBtn').disabled = !c.can_undo;
      renderRawFilters();
    }

    window.openRawClass = fld => { rawFilter = fld; switchTab('raw'); };

    function renderRawFilters(){
      const bar = $('rawFilterBar');
      const total = latestCounts ? latestCounts.raw_total : 0;
      let html = `<button type="button" class="filter-btn ${rawFilter==='all'?'on':''}" onclick="loadRawGallery('all')">Tất cả <span class="mono">(${total})</span></button>`;
      CLASSES.forEach((k, i) => {
        const fld = k.toLowerCase();
        const cnt = latestCounts ? (latestCounts.raw_per_class[k] || 0) : 0;
        html += `<button type="button" class="filter-btn ${rawFilter===fld?'on':''}" onclick="loadRawGallery('${fld}')"><span class="swatch" style="background:${COLORS[i]}"></span>${k} <span class="mono">(${cnt})</span></button>`;
      });
      bar.innerHTML = html;
    }

    function renderRawCards(){
      const grid = $('rawGrid');
      const q = ($('rawSearch').value || '').trim().toLowerCase();
      const filtered = q ? rawItemsCache.filter(it => it.name.toLowerCase().includes(q) || it.cls_name.toLowerCase().includes(q)) : rawItemsCache;
      if(!filtered.length){
        grid.innerHTML = '<div class="empty-state">Chưa có ảnh nào khớp bộ lọc. Chuyển sang tab <b>Thu thập</b> để chụp thêm.</div>';
        return;
      }
      grid.innerHTML = '';
      filtered.forEach(it => {
        const card = document.createElement('article');
        card.className = 'raw-card';
        card.innerHTML =
          `<div class="raw-thumb"><img src="${it.url}" loading="lazy" alt="${it.name}"></div>` +
          `<div class="raw-meta">` +
            `<div class="raw-row">` +
              `<span class="raw-cls"><span class="swatch" style="background:${COLORS[it.cls_id]}"></span>${it.cls_name}</span>` +
              (it.labeled ? `<span class="tag-labeled">${ICON_CHECK}Đã gán</span>` : `<span class="tag-unlabeled">Chưa gán</span>`) +
            `</div>` +
            `<div class="raw-name" title="${it.name}">${it.name}</div>` +
            `<div class="raw-row" style="color:var(--muted)"><span class="mono">${it.size_kb} KB</span><span>${BINS[it.cls_id]}</span></div>` +
            `<div class="raw-actions">` +
              `<button type="button" class="btn sm btn-edit">${ICON_EDIT}<span>Sửa box</span></button>` +
              `<button type="button" class="btn sm danger icon-only btn-del" aria-label="Xóa ${it.name}" title="Xóa ảnh">${ICON_TRASH}</button>` +
            `</div>` +
          `</div>`;
        const openEdit = async () => {
          notify('Đang mở ' + it.name + '…');
          const r = await fetch('/api/raw/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({folder:it.folder, filename:it.name})});
          const res = await r.json();
          if(r.ok){
            switchTab('collect');
            showCaptured(res);
            $('stageBadgeText').textContent = `RAW · ${it.cls_name}/${it.name}`;
          } else notify(res.detail || 'Không mở được ảnh');
        };
        card.querySelector('.raw-thumb').onclick = openEdit;
        card.querySelector('.btn-edit').onclick = openEdit;
        card.querySelector('.btn-del').onclick = async () => {
          if(!confirm(`Xóa vĩnh viễn ảnh ${it.name} và nhãn liên quan?`)) return;
          const r = await fetch(`/api/raw/${encodeURIComponent(it.folder)}/${encodeURIComponent(it.name)}`, {method:'DELETE'});
          const res = await r.json();
          if(r.ok){
            rawItemsCache = rawItemsCache.filter(x => !(x.folder === it.folder && x.name === it.name));
            card.remove();
            renderCounts(res.counts);
            notify('Đã xóa ' + it.name);
          } else notify(res.detail || 'Lỗi xóa ảnh');
        };
        grid.appendChild(card);
      });
    }

    window.loadRawGallery = async function(cls){
      rawFilter = cls || 'all';
      renderRawFilters();
      $('rawGrid').innerHTML = '<div class="empty-state">Đang tải danh sách ảnh…</div>';
      try{
        const d = await (await fetch('/api/raw/list?cls=' + encodeURIComponent(rawFilter))).json();
        rawItemsCache = d.items || [];
        renderCounts(d.counts);
        renderRawCards();
      }catch(e){
        $('rawGrid').innerHTML = '<div class="empty-state">Không tải được danh sách ảnh raw.</div>';
      }
    };

    $('rawSearch').oninput = renderRawCards;
    $('refreshRawBtn').onclick = () => loadRawGallery(rawFilter);

    async function pollInfo(){
      try{
        const d = await (await fetch('/api/info')).json();
        $('camDot').className = 'status-dot ' + (d.cam_online ? 'ok' : 'warn');
        $('camLabel').textContent = d.cam_url ? `CAM ${d.cam_url.replace('http://','')}${d.cam_online?'':' (chờ)'}` : 'CAM: Tự dò…';
        $('mdlDot').className = 'status-dot ' + (d.model_ready ? 'ok' : 'warn');
        $('mdlLabel').textContent = d.model;
        flashOn = !!d.flash_on;
        $('flashText').textContent = flashOn ? 'Flash: Bật' : 'Flash: Tắt';
        $('flashBtn').classList.toggle('flash-on', flashOn);
        $('flashBtn').setAttribute('aria-pressed', String(flashOn));
        renderCounts(d.counts);
      }catch(e){}
    }

    function showLive(){
      token = null; imgObj = null; boxes = []; selIdx = -1; edited = false;
      $('cv').style.display = 'none';
      $('liveStream').style.display = 'block';
      $('liveStream').src = '/api/v1/camera/stream?t=' + Date.now();
      $('stageBadge').classList.remove('captured');
      $('stageBadgeText').textContent = 'LIVE · Đặt rác lên khay rồi bấm Space';
      $('backLiveRow').style.display = 'none';
      $('predName').textContent = 'Đang xem Live';
      $('predBin').textContent = 'Bấm Chụp để YOLO tự đóng khung & đoán';
      $('predPct').textContent = '';
      $('boxList').innerHTML = '';
      $('saveOkBtn').style.display = 'inline-flex'; $('saveOkBtn').disabled = true;
      $('saveFixBtn').style.display = 'none'; $('saveFixBtn').disabled = true;
      $('xanyBtn').disabled = true; $('delBoxBtn').disabled = true;
    }

    function buildClsGrid(){
      const g = $('clsGrid'); g.innerHTML = '';
      CLASSES.forEach((name, i) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'cls-btn' + (i === activeCls ? ' on' : '');
        b.innerHTML =
          `<span class="cls-left"><span class="swatch" style="background:${COLORS[i]}"></span><kbd>${i+1}</kbd><span>${name}</span></span>` +
          `<span class="cls-bin">${BINS[i]}</span>`;
        b.onclick = () => pickClass(i);
        g.appendChild(b);
      });
    }

    function pickClass(i){
      activeCls = i;
      if(selIdx >= 0 && boxes[selIdx]){
        boxes[selIdx].cls_id = i;
        boxes[selIdx].cls_name = CLASSES[i];
        boxes[selIdx].draft = false;
        markEdited();
      }
      buildClsGrid(); draw();
    }

    function markEdited(){
      edited = true;
      $('saveOkBtn').style.display = 'none';
      $('saveFixBtn').style.display = 'inline-flex';
      $('saveFixBtn').disabled = !token || !boxes.length;
      syncSummary();
    }

    function syncSummary(){
      const el = $('boxList'); el.innerHTML = '';
      boxes.forEach((b, i) => {
        const r = document.createElement('div');
        r.className = 'box-row' + (i === selIdx ? ' sel' : '');
        const confTxt = b.draft ? 'gợi ý' : (b.conf < 1 ? Math.round(b.conf * 100) + '%' : 'đã sửa');
        r.innerHTML =
          `<span class="box-row-left"><span class="swatch" style="background:${COLORS[b.cls_id]}"></span><b>${CLASSES[b.cls_id]}</b><span class="box-row-meta">${confTxt}</span></span>` +
          `<span class="box-row-meta">${BINS[b.cls_id]}</span>`;
        r.onclick = () => { selIdx = i; activeCls = b.cls_id; buildClsGrid(); draw(); };
        el.appendChild(r);
      });
      $('delBoxBtn').disabled = selIdx < 0;
      $('xanyBtn').disabled = !token;
      $('saveOkBtn').disabled = !token || !boxes.length;
      $('saveFixBtn').disabled = !token || !boxes.length;

      if(!token) return;
      if(!boxes.length){
        $('predName').textContent = 'Chưa có khung';
        $('predBin').textContent = 'Kéo chuột trên ảnh hoặc bấm X mở X-AnyLabeling';
        $('predPct').textContent = '0';
        return;
      }
      const b = boxes[selIdx >= 0 ? selIdx : 0];
      $('predName').textContent = CLASSES[b.cls_id];
      $('predBin').textContent = `${BINS[b.cls_id]} · ${boxes.length} khung${edited ? ' (đã chỉnh)' : ''}`;
      $('predPct').textContent = b.draft ? '?' : (edited ? 'FIX' : Math.round(b.conf * 100) + '%');
    }

    function draw(){
      if(!imgObj) return;
      ctx.clearRect(0, 0, cv.width, cv.height);
      ctx.drawImage(imgObj, 0, 0, cv.width, cv.height);

      if(cursor){
        ctx.save();
        ctx.strokeStyle = 'rgba(255,255,255,0.42)';
        ctx.lineWidth = 1; ctx.setLineDash([4,4]);
        ctx.beginPath();
        ctx.moveTo(cursor[0]*cv.width, 0); ctx.lineTo(cursor[0]*cv.width, cv.height);
        ctx.moveTo(0, cursor[1]*cv.height); ctx.lineTo(cv.width, cursor[1]*cv.height);
        ctx.stroke(); ctx.restore();
      }

      boxes.forEach((b, i) => {
        const x = b.x1*cv.width, y = b.y1*cv.height, w = (b.x2-b.x1)*cv.width, h = (b.y2-b.y1)*cv.height;
        const col = COLORS[b.cls_id] || '#10B981';
        ctx.strokeStyle = col;
        ctx.lineWidth = i === selIdx ? 2.5 : 1.75;
        if(b.draft) ctx.setLineDash([6,4]); else ctx.setLineDash([]);
        ctx.strokeRect(x, y, w, h); ctx.setLineDash([]);

        const tag = `${CLASSES[b.cls_id]}${b.conf && b.conf < 1 ? ' '+Math.round(b.conf*100)+'%' : ''}`;
        ctx.font = '600 13px "Space Grotesk", system-ui, sans-serif';
        const tw = ctx.measureText(tag).width + 14, ly = y > 24 ? y - 24 : y;
        ctx.fillStyle = col; ctx.fillRect(x, ly, tw, 24);
        ctx.fillStyle = '#FFFFFF'; ctx.fillText(tag, x + 7, ly + 16);

        if(i === selIdx){
          [[x,y],[x+w/2,y],[x+w,y],[x,y+h/2],[x+w,y+h/2],[x,y+h],[x+w/2,y+h],[x+w,y+h]].forEach(([hx,hy]) => {
            ctx.fillStyle = '#FFFFFF'; ctx.strokeStyle = '#090B0E'; ctx.lineWidth = 1.5;
            ctx.fillRect(hx-4.5, hy-4.5, 9, 9); ctx.strokeRect(hx-4.5, hy-4.5, 9, 9);
          });
        }
      });
      syncSummary();
    }

    function showCaptured(d){
      token = d.token; boxes = d.boxes || []; selIdx = boxes.length ? 0 : -1;
      edited = boxes.some(b => b.draft);
      if(selIdx >= 0) activeCls = boxes[0].cls_id;
      buildClsGrid();
      $('liveStream').style.display = 'none';
      $('cv').style.display = 'block';
      $('backLiveRow').style.display = 'block';
      $('stageBadge').classList.add('captured');
      $('stageBadgeText').textContent = 'ĐÃ CHỤP · Kéo đỉnh để chỉnh khung, bấm 1–7 đổi lớp hoặc X mở X-AnyLabeling';
      $('saveOkBtn').style.display = edited ? 'none' : 'inline-flex';
      $('saveFixBtn').style.display = edited ? 'inline-flex' : 'none';

      const im = new Image();
      im.onload = () => { imgObj = im; cv.width = im.width; cv.height = im.height; draw(); };
      im.src = d.image_data_url;
    }

    async function doCapture(){
      $('capBtn').disabled = true;
      try{
        const r = await fetch('/api/capture', {method:'POST'});
        const d = await r.json();
        if(!r.ok) throw new Error(d.detail || 'Lỗi chụp ảnh');
        showCaptured(d);
      }catch(e){ notify(e.message); }
      $('capBtn').disabled = false;
    }

    async function doSave(){
      if(!token || !boxes.length) return;
      try{
        const r = await fetch('/api/save', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({token, was_correct: !edited, boxes})
        });
        const d = await r.json();
        if(!r.ok) throw new Error(d.detail || 'Lưu lỗi');
        renderCounts(d.counts);
        notify(`Đã lưu ${d.saved_as} vào Dataset`);
        showLive();
      }catch(e){ notify(e.message); }
    }

    async function openXAny(){
      if(!token) return;
      $('xanyBtn').disabled = true;
      notify('Đang mở X-AnyLabeling… (sửa xong đóng cửa sổ để tự đồng bộ)');
      try{
        const r = await fetch('/api/xany/open', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({token, boxes})
        });
        const d = await r.json();
        if(!r.ok) throw new Error(d.detail || 'Không mở được X-AnyLabeling');
        boxes = d.boxes || [];
        selIdx = boxes.length ? 0 : -1;
        if(selIdx >= 0) activeCls = boxes[0].cls_id;
        buildClsGrid(); markEdited(); draw();
        notify(`Đã đồng bộ ${boxes.length} khung từ X-AnyLabeling — bấm Enter để lưu`);
      }catch(e){ notify(e.message); }
      $('xanyBtn').disabled = !token;
    }

    function pos(e){
      const r = cv.getBoundingClientRect();
      return [Math.max(0, Math.min(1, (e.clientX - r.left)/r.width)), Math.max(0, Math.min(1, (e.clientY - r.top)/r.height))];
    }

    cv.onmousedown = e => {
      if(!imgObj) return;
      const [nx, ny] = pos(e);
      const tx = 10 / cv.getBoundingClientRect().width, ty = 10 / cv.getBoundingClientRect().height;
      if(!drawForce && selIdx >= 0 && boxes[selIdx]){
        const b = boxes[selIdx], mx = (b.x1+b.x2)/2, my = (b.y1+b.y2)/2;
        const handles = [['nw',b.x1,b.y1],['n',mx,b.y1],['ne',b.x2,b.y1],['w',b.x1,my],['e',b.x2,my],['sw',b.x1,b.y2],['s',mx,b.y2],['se',b.x2,b.y2]];
        for(const [m,hx,hy] of handles){
          if(Math.abs(nx-hx) <= tx && Math.abs(ny-hy) <= ty){ drag = {mode:m, sx:nx, sy:ny, o:{...b}}; return; }
        }
      }
      if(!drawForce){
        for(let i = boxes.length - 1; i >= 0; i--){
          const b = boxes[i];
          if(nx >= b.x1 && nx <= b.x2 && ny >= b.y1 && ny <= b.y2){
            selIdx = i; activeCls = b.cls_id; buildClsGrid();
            drag = {mode:'move', sx:nx, sy:ny, o:{...b}}; draw(); return;
          }
        }
      }
      drawForce = false; $('drawModeBtn').classList.remove('cta');
      const nb = {cls_id:activeCls, cls_name:CLASSES[activeCls], conf:1, draft:false, x1:nx, y1:ny, x2:nx, y2:ny};
      boxes.push(nb); selIdx = boxes.length - 1;
      drag = {mode:'new', sx:nx, sy:ny, o:{...nb}}; markEdited(); draw();
    };

    window.onmousemove = e => {
      if(cv.style.display === 'block'){ cursor = pos(e); if(!drag) draw(); }
      if(!drag || selIdx < 0) return;
      const [nx, ny] = pos(e), b = boxes[selIdx], o = drag.o;
      if(drag.mode === 'new'){ b.x1 = Math.min(drag.sx,nx); b.y1 = Math.min(drag.sy,ny); b.x2 = Math.max(drag.sx,nx); b.y2 = Math.max(drag.sy,ny); }
      else if(drag.mode === 'move'){
        const w = o.x2-o.x1, h = o.y2-o.y1;
        b.x1 = Math.min(1-w, Math.max(0, o.x1 + nx - drag.sx));
        b.y1 = Math.min(1-h, Math.max(0, o.y1 + ny - drag.sy));
        b.x2 = b.x1 + w; b.y2 = b.y1 + h; markEdited();
      } else {
        if(drag.mode.includes('n')) b.y1 = Math.min(o.y2-0.01, ny);
        if(drag.mode.includes('s')) b.y2 = Math.max(o.y1+0.01, ny);
        if(drag.mode.includes('w')) b.x1 = Math.min(o.x2-0.01, nx);
        if(drag.mode.includes('e')) b.x2 = Math.max(o.x1+0.01, nx);
        markEdited();
      }
      draw();
    };

    window.onmouseup = () => {
      if(!drag) return;
      if(selIdx >= 0 && boxes[selIdx] && ((boxes[selIdx].x2 - boxes[selIdx].x1) < 0.012 || (boxes[selIdx].y2 - boxes[selIdx].y1) < 0.012)){
        boxes.splice(selIdx, 1); selIdx = boxes.length - 1;
      }
      drag = null; draw();
    };

    $('capBtn').onclick = doCapture;
    $('backLiveBtn').onclick = showLive;
    $('saveOkBtn').onclick = doSave;
    $('saveFixBtn').onclick = doSave;
    $('xanyBtn').onclick = openXAny;
    $('drawModeBtn').onclick = () => { drawForce = !drawForce; $('drawModeBtn').classList.toggle('cta', drawForce); };
    $('delBoxBtn').onclick = () => { if(selIdx >= 0){ boxes.splice(selIdx,1); selIdx = boxes.length-1; markEdited(); draw(); } };

    $('rescanBtn').onclick = async () => {
      $('rescanBtn').disabled = true; notify('Đang quét mạng LAN & mDNS tìm ESP32-CAM…');
      const d = await (await fetch('/api/rescan', {method:'POST'})).json();
      $('rescanBtn').disabled = false; pollInfo();
      notify(d.cam_url ? `Đã tìm thấy ESP32-CAM tại ${d.cam_url}` : 'Chưa thấy ESP32-CAM trên mạng hiện tại');
    };

    $('saveIpBtn').onclick = async () => {
      const url = $('manualIp').value.trim();
      await fetch('/api/v1/devices/manual', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({role:'cam', url})});
      notify(url ? `Đã đặt IP CAM: ${url}` : 'Đã xóa IP thủ công (chuyển sang tự dò)');
      pollInfo(); showLive();
    };

    $('flashBtn').onclick = async () => {
      const r = await fetch('/api/flash', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({on:!flashOn})});
      const d = await r.json();
      if(r.ok){ flashOn = d.flash_on; pollInfo(); } else notify(d.detail || 'Lỗi bật/tắt Flash');
    };

    $('fileIn').onchange = async e => {
      const f = e.target.files[0]; if(!f) return;
      const fd = new FormData(); fd.append('file', f);
      const r = await fetch('/api/upload', {method:'POST', body:fd});
      const d = await r.json();
      if(r.ok){ switchTab('collect'); showCaptured(d); } else notify(d.detail || 'Lỗi tải ảnh');
      e.target.value = '';
    };

    $('undoBtn').onclick = async () => {
      const r = await fetch('/api/undo', {method:'POST'});
      const d = await r.json();
      if(r.ok){ renderCounts(d.counts); notify('Đã hoàn tác ảnh vừa lưu'); }
    };

    window.onkeydown = e => {
      if(e.target.tagName === 'INPUT' || activeTab !== 'collect') return;
      if(e.code === 'Space'){ e.preventDefault(); if(!$('capBtn').disabled) doCapture(); }
      else if(e.code === 'Enter' && token){ e.preventDefault(); doSave(); }
      else if(e.code === 'Escape' && token){ e.preventDefault(); showLive(); }
      else if(e.key === 'r' || e.key === 'R'){ if(token) $('drawModeBtn').click(); }
      else if(e.key === 'x' || e.key === 'X'){ if(token && !$('xanyBtn').disabled) openXAny(); }
      else if((e.code === 'Delete' || e.code === 'Backspace') && selIdx >= 0){ e.preventDefault(); $('delBoxBtn').click(); }
      else if(e.key >= '1' && e.key <= '7'){ pickClass(parseInt(e.key,10) - 1); }
    };

    buildClsGrid();
    pollInfo();
    setInterval(pollInfo, 4000);
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8010)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    uvicorn.run(create_collect_app(http_port=args.port), host=args.host, port=args.port)
