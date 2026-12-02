"""Turn raw match scores into calibrated confidence.

The engine's raw score ranks candidates well, but its scale is not a probability: on the
independent benchmark many correct answers scored under 40 while some 60s were wrong. A
calibration curve maps the raw score of a top candidate to how often a top candidate with
that score was actually the right source, so "80" means about 8 in 10 are right.

Curves are fitted by ``benchmarks/calibrate.py`` on development data only (the benchmark's
development tables and the bundled samples) and stored in ``calibration.json``. There is one
curve per setting that changes the score's scale: table or column level, embeddings on or
off, and a project glossary on or off. Each curve is a list of (raw, calibrated) knots,
non-decreasing, applied with linear interpolation, so candidate order never changes.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

DEFAULT_PATH = Path(__file__).with_name("calibration.json")


def curve_key(level: str, embeddings: bool, glossary: bool) -> str:
    return f"{level}|{'embeddings' if embeddings else 'keywords'}|{'glossary' if glossary else 'plain'}"


class Calibrator:
    def __init__(self, curves: dict[str, list[list[float]]] | None = None, meta: dict | None = None):
        self.curves = {}
        for key, knots in (curves or {}).items():
            xs = np.asarray([k[0] for k in knots], dtype=float)
            ys = np.maximum.accumulate(np.clip([k[1] for k in knots], 0, 100))
            if len(xs) < 2 or np.any(np.diff(xs) <= 0):
                raise ValueError(f"Calibration curve {key!r} needs increasing raw scores.")
            self.curves[key] = (xs, ys)
        self.meta = meta or {}

    @classmethod
    def identity(cls) -> "Calibrator":
        """No calibration: scores pass through unchanged (used to collect raw scores)."""
        return cls()

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> "Calibrator":
        path = Path(path)
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data.get("curves"), data.get("meta"))

    def has(self, key: str) -> bool:
        return key in self.curves

    def __call__(self, raw: float, key: str) -> float:
        curve = self.curves.get(key)
        if curve is None:
            return float(raw)
        xs, ys = curve
        return float(np.interp(raw, xs, ys))


_default: Calibrator | None = None


def default_calibrator() -> Calibrator:
    global _default
    if _default is None:
        _default = Calibrator.load()
    return _default
