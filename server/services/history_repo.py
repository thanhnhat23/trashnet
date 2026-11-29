"""SQLite history with thumbnail files."""
import csv
import io
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from config import VAR_DIR
from domain import labels


class HistoryRepo:
    def __init__(self, db_path: Path | None = None, thumbs_dir: Path | None = None):
        self.db_path = Path(db_path) if db_path else VAR_DIR / "history.db"
        self.thumbs = Path(thumbs_dir) if thumbs_dir else VAR_DIR / "thumbs"
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS history (id TEXT PRIMARY KEY, ts REAL, label TEXT, bin INTEGER,"
            " confidence REAL, uncertain INTEGER, source TEXT)")
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(history)")}
        for col, typ in (("weight_g", "REAL"), ("price_vnd", "INTEGER"),
                         ("item", "TEXT"), ("item_conf", "REAL"), ("raw_scores", "TEXT")):   # older databases get the new columns, rows stay NULL
            if col not in cols:
                self._db.execute(f"ALTER TABLE history ADD COLUMN {col} {typ}")
        self._db.commit()

    def add(self, label: str, confidence: float, uncertain: bool, source: str,
            image: Optional[np.ndarray] = None, weight_g: Optional[float] = None,
            price_vnd: Optional[int] = None, item: Optional[str] = None, item_conf: Optional[float] = None,
            raw_scores: Optional[dict] = None) -> dict:
        rec_id = uuid.uuid4().hex[:12]
        rec = {"id": rec_id, "ts": time.time(), "label": label, "bin": labels.bin_of(label),
               "confidence": round(confidence, 4), "uncertain": bool(uncertain), "source": source,
               "weight_g": weight_g, "price_vnd": price_vnd, "item": item,
               "item_conf": round(item_conf, 4) if item_conf is not None else None, "raw_scores": raw_scores or {}}
        if image is not None:
            h, w = image.shape[:2]
            scale = 160 / max(h, w)
            thumb = cv2.resize(image, (max(1, int(w * scale)), max(1, int(h * scale))))
            cv2.imwrite(str(self.thumbs / f"{rec_id}.jpg"), thumb, [cv2.IMWRITE_JPEG_QUALITY, 70])
        with self._lock:
            self._db.execute(
                "INSERT INTO history (id, ts, label, bin, confidence, uncertain, source, weight_g, price_vnd,"
                " item, item_conf, raw_scores) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["id"], rec["ts"], rec["label"], rec["bin"], rec["confidence"],
                 int(rec["uncertain"]), rec["source"], weight_g, price_vnd,
                 item, rec["item_conf"], json.dumps(rec["raw_scores"]) if raw_scores else None))
            self._db.commit()
        return rec

    def _row(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["uncertain"] = bool(d["uncertain"])
        try:
            d["raw_scores"] = json.loads(d["raw_scores"]) if d.get("raw_scores") else {}
        except ValueError:
            d["raw_scores"] = {}
        d["thumb"] = f"/api/v1/history/{d['id']}/thumb" if (self.thumbs / f"{d['id']}.jpg").exists() else ""
        return d

    def list(self, limit: int = 100, offset: int = 0, label: str = "") -> list[dict]:
        sql, args = "SELECT * FROM history", []
        if label:
            sql += " WHERE label=?"
            args.append(label)
        sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        with self._lock:
            return [self._row(r) for r in self._db.execute(sql, args)]

    def delete(self, rec_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM history WHERE id=?", (rec_id,))
            self._db.commit()
        (self.thumbs / f"{rec_id}.jpg").unlink(missing_ok=True)

    def clear(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM history")
            self._db.commit()
        for f in self.thumbs.glob("*.jpg"):
            f.unlink(missing_ok=True)

    def stats(self, days: int = 14) -> dict:
        with self._lock:
            by_label = {r["label"]: r["n"] for r in self._db.execute(
                "SELECT label, COUNT(*) n FROM history GROUP BY label")}
            by_day = [dict(r) for r in self._db.execute(
                "SELECT date(ts,'unixepoch','localtime') day, COUNT(*) n,"
                " ROUND(COALESCE(SUM(weight_g), 0), 1) g, COALESCE(SUM(price_vnd), 0) vnd FROM history "
                "WHERE ts > ? GROUP BY day ORDER BY day", (time.time() - days * 86400,))]
            w = {r["label"]: (r["g"], r["vnd"], r["n"]) for r in self._db.execute(
                "SELECT label, ROUND(COALESCE(SUM(weight_g), 0), 1) g, COALESCE(SUM(price_vnd), 0) vnd,"
                " COUNT(weight_g) n FROM history GROUP BY label")}
            by_item = {r["item"]: {"n": r["n"], "avg_conf": round(r["c"] or 0, 4), "uncertain": r["u"]} for r in self._db.execute(
                "SELECT item, COUNT(*) n, AVG(item_conf) c, SUM(uncertain) u FROM history WHERE item IS NOT NULL"
                " GROUP BY item ORDER BY n DESC")}
            avg = self._db.execute("SELECT AVG(confidence) FROM history").fetchone()[0]
            unc = self._db.execute("SELECT COUNT(*) FROM history WHERE uncertain=1").fetchone()[0]
        total = sum(by_label.values())
        return {"total": total, "by_label": {k: by_label.get(k, 0) for k in labels.LABEL_IDS},
                "by_day": by_day, "avg_confidence": round(avg or 0, 4), "uncertain": unc,
                "weight_g": round(sum(v[0] for v in w.values()), 1), "price_vnd": int(sum(v[1] for v in w.values())),
                "weighed": sum(v[2] for v in w.values()), "by_item": by_item,
                "by_label_weight": {k: w.get(k, (0, 0, 0))[0] for k in labels.LABEL_IDS},
                "by_label_price": {k: int(w.get(k, (0, 0, 0))[1]) for k in labels.LABEL_IDS}}

    def export_csv(self) -> str:
        """Every record, newest first, one column per raw class score (for tuning the training)."""
        with self._lock:
            rows = [self._row(r) for r in self._db.execute("SELECT * FROM history ORDER BY ts DESC")]
        raw_cols = sorted({k for r in rows for k in r["raw_scores"]})
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["id", "time", "bin", "label", "item", "item_conf", "confidence", "uncertain", "source", "weight_g",
                    "price_vnd"] + [f"score_{k}" for k in raw_cols])
        for r in rows:
            w.writerow([r["id"], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])), r["bin"], r["label"],
                        r.get("item") or "", r.get("item_conf") if r.get("item_conf") is not None else "", r["confidence"],
                        int(r["uncertain"]), r["source"], r["weight_g"] if r["weight_g"] is not None else "",
                        r["price_vnd"] if r["price_vnd"] is not None else ""] + [r["raw_scores"].get(k, "") for k in raw_cols])
        return out.getvalue()

    def thumb_path(self, rec_id: str) -> Path:
        return self.thumbs / f"{Path(rec_id).name}.jpg"
