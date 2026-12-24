"""Models load in the background: the API answers at once and says "model_loading" until they are ready."""
import time

from fastapi.testclient import TestClient

from config import Settings
from conftest import colour_classifier
from main import create_app
from services.container import Container
from services.history_repo import HistoryRepo
from services.inference import Classifier


class SlowClassifier(Classifier):
    def load(self) -> bool:
        time.sleep(0.8)
        self._fn = colour_classifier
        return True


def _app(tmp_path, cls):
    c = Container(Settings(tmp_path / "s.json"), cls, HistoryRepo(tmp_path / "h.db", tmp_path / "t"))
    c.detector.model_path = tmp_path / "none-det.pt"
    cls.model_path = tmp_path / "none.pt"
    return c, create_app(c, network=False, background_models=True)


def test_api_answers_while_models_load(tmp_path):
    c, app = _app(tmp_path, SlowClassifier())
    with TestClient(app) as cli:
        t0 = time.monotonic()
        h = cli.get("/api/v1/health").json()
        assert time.monotonic() - t0 < 0.5 and h["model"]["state"] == "loading"
        assert cli.get("/api/v1/devices").status_code == 200            # non-model features work
        assert cli.post("/api/v1/predict", content=b"x").json()["error"] == "model_loading"
        assert cli.post("/api/v1/sort/capture", json={}).json()["error"] == "model_loading"
        for _ in range(60):
            if cli.get("/api/v1/health").json()["model"]["state"] == "ready":
                break
            time.sleep(0.1)
        m = cli.get("/api/v1/health").json()["model"]
        assert m["state"] == "ready" and m["available"] and "total" in m["timings"]
        assert cli.post("/api/v1/predict", content=b"x").json()["error"] != "model_loading"


def test_missing_models_end_in_error_not_loading(tmp_path):
    c, app = _app(tmp_path, Classifier(model_path=tmp_path / "none.pt"))
    with TestClient(app) as cli:
        for _ in range(50):
            if cli.get("/api/v1/health").json()["model"]["state"] != "loading":
                break
            time.sleep(0.1)
        m = cli.get("/api/v1/health").json()["model"]
        assert m["state"] == "error" and "not found" in m["error"]
