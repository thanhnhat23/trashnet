"""Actuator proxy routes (status, calibration, manual control)."""
from fastapi import APIRouter, Depends, HTTPException, Request

from api.deps import require_key, tn
from domain.schemas import Control, ScaleCal
from services.device_clients import DeviceError

router = APIRouter(prefix="/actuator", tags=["actuator"])


@router.get("/status")
async def status(request: Request):
    try:
        return {"online": True, **await tn(request).act.status()}
    except DeviceError as exc:
        return {"online": False, "error": str(exc)}


@router.get("/calib")
async def calib_get(request: Request):
    try:
        return await tn(request).act.calib_get()
    except DeviceError as exc:
        raise HTTPException(502, str(exc))


@router.post("/calib", dependencies=[Depends(require_key)])
async def calib_set(request: Request, values: dict):
    try:
        return await tn(request).act.calib_set(values)
    except DeviceError as exc:
        raise HTTPException(502, str(exc))


@router.get("/backup")
async def backup_get(request: Request):
    """What is in server/var/device_config.json (calibration + scale data copied from the board)."""
    c = tn(request)
    data = c.backup.get("actuator")
    return {"path": str(c.backup.path), "updated": data.get("updated"), "has_calib": "calib" in data, "has_scale": "scale" in data}


@router.post("/backup/restore", dependencies=[Depends(require_key)])
async def backup_restore(request: Request):
    """Push the saved calibration and scale data back to the board."""
    try:
        return await tn(request).orch.restore_now()
    except DeviceError as exc:
        raise HTTPException(502, str(exc))


@router.post("/control", dependencies=[Depends(require_key)])
async def control(request: Request, c: Control):
    act = tn(request).act
    routes = {
        "bin": lambda: act.action(c.bin, "manual", "manual"),
        "rotate": lambda: act.post("/rotate", {"bin": c.bin}),
        "dump": lambda: act.post("/servo", {"dump": 1}),
        "lid_open": lambda: act.post("/servo", {"lid": "open"}),
        "lid_close": lambda: act.post("/servo", {"lid": "close"}),
        "servo": lambda: act.post("/servo", {"angle": c.angle}),
        "lid_angle": lambda: act.post("/servo", {"lid_angle": c.angle}),
        "jog": lambda: act.post("/jog", {"dir": c.dir, "ms": c.ms}),
        "home_set": lambda: act.post("/home/set"),
        "neutral": lambda: act.post("/calib/neutral", {"us": c.us}),
    }
    if c.action not in routes:
        raise HTTPException(400, "unknown action")
    try:
        res = await routes[c.action]()
    except DeviceError as exc:
        raise HTTPException(502, str(exc))
    code, body = res if isinstance(res, tuple) else (200, res)
    if isinstance(body, dict) and body.get("error") == "bin_full":
        raise HTTPException(409, f"Ngăn {c.bin} đã đầy, hãy đổ rác trước khi chạy")
    if code == 409 or (isinstance(body, dict) and body.get("error") == "busy"):
        raise HTTPException(409, "Actuator đang bận, thử lại sau")
    if isinstance(body, dict) and body.get("error"):
        raise HTTPException(400, str(body["error"]))
    return body


_SCALE_ERRORS = {
    "busy": "Actuator đang chạy, đợi xong rồi thử lại",
    "unstable": "Số cân chưa ổn định, đợi 1–2 giây rồi thử lại",
    "no_signal": "Không đọc được tín hiệu cân: kiểm tra dây HX711 và khối lượng mẫu (10–5000 g)",
}


async def _scale(request: Request, action: str, body: dict | None = None):
    try:
        code, data = await tn(request).act.scale(action, body)
    except DeviceError as exc:
        raise HTTPException(502, str(exc))
    if code >= 400 or data.get("error"):
        raise HTTPException(409 if code == 409 else 400, _SCALE_ERRORS.get(data.get("error", ""), f"actuator {code}"))
    return {"ok": True}


@router.post("/scale/tare", dependencies=[Depends(require_key)])
async def scale_tare(request: Request):
    """Zero the scale (the scale bin must be empty)."""
    return await _scale(request, "tare")


@router.post("/scale/cal", dependencies=[Depends(require_key)])
async def scale_cal(request: Request, c: ScaleCal):
    """Calibrate with a known mass on the scale (after taring)."""
    return await _scale(request, "cal", {"grams": c.grams})
