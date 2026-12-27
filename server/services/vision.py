"""Classical vision helpers: tray presence, sharpness gate, letterbox."""
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import cv2
import numpy as np

MIN_DIFF = 22
MAX_AREA_FRAC = 0.9


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int
    area_frac: float

    def as_list(self) -> list[int]:
        return [self.x, self.y, self.x + self.w, self.y + self.h]


def decode_jpeg(data: bytes) -> Optional[np.ndarray]:
    arr = np.frombuffer(data, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR) if arr.size else None


def encode_jpeg(img: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


def to_gray(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(gray, (7, 7), 0)


def trim_battery_shadow(frame: np.ndarray, box: Box) -> Box:
    """Trim soft margins while keeping the cap and body edges of a cylindrical cell."""
    x1, y1, x2, y2 = box.as_list()
    if min(box.w, box.h) < 24 or max(box.w, box.h) < 1.35 * min(box.w, box.h):
        return box
    # Include context so edges touching the predicted box are still visible.
    left, top = max(0, x1 - 5), max(0, y1 - 5)
    gray = to_gray(frame[top:y2 + 5, left:x2 + 5])
    edges = cv2.Canny(gray, 15, 40, L2gradient=True)
    edges = edges[y1 - top:y2 - top, x1 - left:x2 - left]
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    parts = [c for c in contours if len(c) >= 12]
    if not parts:
        return box
    x, y, w, h = cv2.boundingRect(np.concatenate(parts))
    # A highlight or just the terminal is insufficient evidence to crop.
    if (max(w, h) > 1.45 * min(w, h) or min(w, h) < 0.6 * min(box.w, box.h)
            or w * h < 0.18 * box.w * box.h):
        return box
    pad = max(4, round(0.08 * min(w, h)))
    left, top = max(0, x - pad), max(0, y - pad)
    width = min(box.w, x + w + pad) - left
    height = min(box.h, y + h + pad) - top
    if width * height > 0.85 * box.w * box.h:
        return box
    return Box(x1 + left, y1 + top, width, height, width * height / float(frame.shape[0] * frame.shape[1]))


def sharpness(img: np.ndarray) -> float:
    """Variance of the Laplacian; low values mean a blurry image."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def letterbox(img: np.ndarray, size: int, fill: int = 114) -> np.ndarray:
    """Resize keeping aspect ratio and pad to a size x size square."""
    h, w = img.shape[:2]
    scale = size / max(h, w)
    nh, nw = max(1, round(h * scale)), max(1, round(w * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), fill, np.uint8)
    top, left = (size - nh) // 2, (size - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized
    return canvas


def _rim_lines(frame: np.ndarray) -> Optional[np.ndarray]:
    """Rim angles and distances from center in normalized 800x600 coordinates."""
    small = cv2.resize(frame, (800, 600), interpolation=cv2.INTER_AREA)
    # The vertical left edge can remain visible after its diagonal leaves the frame.
    edges = np.full((3, 2), np.nan)
    longest = [20., 20., 35.]
    detector = cv2.createLineSegmentDetector()
    for side in (0, 1):
        roi = small[360:, :216] if side == 0 else small[360:, -216:]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # Stretch local contrast without comparing brightness to a saved image.
        gray = cv2.addWeighted(gray, 1.6, gray, 0, 128 - 1.6 * float(np.median(gray)))
        lines = detector.detect(gray)[0]
        if lines is None:
            return None
        for x1, y1, x2, y2 in lines.reshape(-1, 4):
            dx, dy = x2 - x1, y2 - y1
            length = np.hypot(dx, dy)
            if length < 20:
                continue
            angle = float(np.degrees(np.arctan2(dy, dx))) % 180
            if side:
                angle -= 180
            edge = side
            if side == 0 and 74 < angle <= 100 and max(x1, x2) < 100:
                edge = 2
            elif not 26 <= (angle if side == 0 else -angle) <= 74:
                continue
            if length < longest[edge]:
                continue
            x, y = x1 + (584 if side else 0) - 400, y1 + 60
            distance = abs(x * dy - y * dx) / length
            edges[edge], longest[edge] = (angle, distance), length
    return edges if np.isfinite(edges[1, 0]) and np.isfinite(edges[[0, 2], 0]).any() else None


class TrayReference:
    """Empty-tray reference image, refreshed slowly while the tray stays empty."""

    def __init__(self) -> None:
        self.gray: Optional[np.ndarray] = None
        self._rim = None

    @property
    def ready(self) -> bool:
        return self.gray is not None

    def set(self, frame: np.ndarray) -> None:
        self.gray = to_gray(frame).astype(np.float32)
        self._rim = _rim_lines(frame)

    def misaligned(self, frame: np.ndarray) -> bool:
        """A missing edge is inconclusive. Only explicit calibration moves the rim baseline."""
        if self._rim is None:
            return False
        current = _rim_lines(frame)
        if current is None:
            return False
        delta = current - self._rim
        for left in (0, 2):
            angles, offsets = delta[[left, 1]].T
            if not np.isfinite(angles).all():
                continue
            # Require consistent rotation or large perpendicular displacement on both sides.
            if (abs(angles.mean()) >= 7 and abs(angles[0] - angles[1]) <= 5
                    and max(abs(offsets)) <= 32):
                return True
            if max(abs(angles)) <= 4 and min(abs(offsets)) >= 24:
                return True
        return False

    def update(self, frame: np.ndarray, alpha: float = 0.05) -> None:
        g = to_gray(frame).astype(np.float32)
        if self.gray is None or self.gray.shape != g.shape:
            self.gray = g
        else:
            self.gray = (1 - alpha) * self.gray + alpha * g


@lru_cache(maxsize=4)
def _tray_interior(height: int, width: int) -> np.ndarray:
    """Central footprint shared by the tray's home and slightly rotated positions."""
    mask = np.zeros((height, width), np.uint8)
    cv2.ellipse(mask, (width // 2, height // 2), (round(width * .40), round(height * .42)),
                0, 0, 360, 1, -1)
    mask.flags.writeable = False
    return mask


def overlaps_tray(height: int, width: int, x1: int, y1: int, x2: int, y2: int) -> bool:
    """In Auto, ignore rim detections with less than a third of the box over the tray."""
    region = _tray_interior(height, width)[y1:y2, x1:x2]
    return bool(region.size and np.count_nonzero(region) * 3 >= region.size)


def hand_in_frame(frame: np.ndarray) -> bool:
    """Heuristic for a bare hand reaching from the image edge into the tray."""
    small = cv2.resize(frame, (160, 120), interpolation=cv2.INTER_AREA)
    ycc = cv2.cvtColor(small, cv2.COLOR_BGR2YCrCb)
    skin = cv2.inRange(ycc, (35, 133, 78), (245, 175, 123))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    skin = cv2.morphologyEx(skin, cv2.MORPH_OPEN, kernel)
    skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, kernel)
    h, w = skin.shape
    interior = _tray_interior(h, w)
    _, regions, stats, _ = cv2.connectedComponentsWithStats(skin)
    for i, (x, y, width, height, area) in enumerate(stats[1:], 1):
        if area < skin.size * 0.06 or area < width * height * 0.30:
            continue
        if min(x, y, w - x - width, h - y - height) > 0:
            continue
        region = (regions == i).astype(np.uint8)
        # A wrist spans the edge and the palm is broad. Narrow strips of
        # printed cardboard can share the same colour.
        if max(edge.sum() for edge in (region[0], region[-1], region[:, 0], region[:, -1])) < 20:
            continue
        if np.count_nonzero(region & interior) >= skin.size * 0.03 and (
                cv2.distanceTransform(region, cv2.DIST_L2, 5).max() >= 14):
            return True
    return False


def tray_moving(first: np.ndarray, last: np.ndarray) -> bool:
    """Ignore exposure shifts and rim motion, wait for the item to settle."""
    def sample(frame):
        return to_gray(cv2.resize(frame, (160, 120), interpolation=cv2.INTER_AREA)).astype(np.int16)

    delta = sample(last) - sample(first)
    change = np.abs(delta - np.median(delta)) > 22
    return np.count_nonzero(change & _tray_interior(*delta.shape)) > delta.size * 0.015


def _tray_diff(gray: np.ndarray, background: np.ndarray) -> np.ndarray:
    """Allow tray markings and rim edges to move slightly after a cycle."""
    gray = gray - np.median(gray - background)
    radius = max(2, round(min(gray.shape) * 0.02))
    kernel = np.ones((2 * radius + 1, 2 * radius + 1), np.uint8)
    # Count only differences outside the local range of the empty tray.
    return np.abs(gray - np.clip(gray, cv2.erode(background, kernel), cv2.dilate(background, kernel)))


def find_object(frame: np.ndarray, ref: TrayReference, min_area_frac: float = 0.015,
                min_diff: int = MIN_DIFF, *, tray_only: bool = False) -> Optional[Box]:
    """Return the bbox of the largest region differing from the empty tray, or None.

    min_diff is the smallest grey-level change that counts; a white tray with white paper needs ~6-10.
    The threshold also rises with the measured sensor noise so a low min_diff does not trigger on grain.
    """
    if not ref.ready:
        return None
    gray = to_gray(frame).astype(np.float32)
    ref_gray = ref.gray
    if ref_gray.shape != gray.shape:
        ref_gray = cv2.resize(ref_gray, (gray.shape[1], gray.shape[0]))
    if min_diff < MIN_DIFF:  # low-contrast mode: blur away grain before differencing
        gray, ref_gray = cv2.GaussianBlur(gray, (7, 7), 0), cv2.GaussianBlur(ref_gray, (7, 7), 0)
    residual = _tray_diff(gray, ref_gray)
    noise = 1.4826 * float(np.median(residual))
    diff = np.clip(residual, 0, 255).astype(np.uint8)
    if tray_only:
        # Exclude moving edges before thresholding so the rim cannot hide a real item.
        diff *= _tray_interior(*diff.shape)
    otsu, _ = cv2.threshold(diff, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = max(min_diff, 4.0 * noise, otsu if min_diff >= MIN_DIFF else 0)
    _, mask = cv2.threshold(diff, thr, 255, cv2.THRESH_BINARY)
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    k_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k_close)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k_open)
    # A thin closed rim encloses the whole tray without changing its interior.
    # Count actual changed pixels and keep separate objects inside the rim.
    count, components, stats, _ = cv2.connectedComponentsWithStats(mask)
    contrast = None
    for i in sorted(range(1, count), key=lambda j: stats[j, cv2.CC_STAT_AREA], reverse=True):
        x, y, w, h, area = stats[i].tolist()
        frac = area / mask.size
        if not min_area_frac <= frac <= MAX_AREA_FRAC:
            continue
        if tray_only:
            # A soft shadow can fill one side of the tray. Require a visible
            # edge in the camera image, not just the artificial mask boundary.
            if contrast is None:
                contrast = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, np.ones((7, 7), np.uint8))
            region = (components[y:y+h, x:x+w] == i).astype(np.uint8)
            contours, _ = cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            edge = max(contours, key=len)[:, 0]
            values = contrast[y + edge[:, 1], x + edge[:, 0]]
            if np.mean(values >= max(5, min_diff * 0.6)) < 0.25:
                continue
        return Box(x, y, w, h, float(frac))
    return None


def crop_box(frame: np.ndarray, box: Optional[Box], pad: float = 0.1) -> np.ndarray:
    """Crop the box with relative padding; whole frame when box is None."""
    if box is None:
        return frame
    ph, pw = int(box.h * pad), int(box.w * pad)
    h, w = frame.shape[:2]
    x1, y1 = max(0, box.x - pw), max(0, box.y - ph)
    x2, y2 = min(w, box.x + box.w + pw), min(h, box.y + box.h + ph)
    return frame[y1:y2, x1:x2]
