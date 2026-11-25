"""OCR motor adaptörü. Motor çıktısını ortak Box listesine çevirir."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass
class Box:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float
    angle: float  # üst kenarın eğimi (radyan)

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def w(self):
        return self.x1 - self.x0

    @property
    def h(self):
        return self.y1 - self.y0


class RapidEngine:
    """RapidOCR (PaddleOCR modelleri, ONNX Runtime CPU)."""

    name = "rapidocr"

    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR
        self._eng = RapidOCR()

    def __call__(self, img_bgr: np.ndarray) -> list[Box]:
        res, _ = self._eng(img_bgr)
        boxes = []
        for pts, text, conf in res or []:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            (ax, ay), (bx, by) = pts[0], pts[1]
            angle = math.atan2(by - ay, bx - ax) if bx != ax else 0.0
            boxes.append(Box(str(text), float(conf), min(xs), min(ys), max(xs), max(ys), angle))
        return boxes


def get_engine(name: str = "rapid"):
    if name == "rapid":
        return RapidEngine()
    raise ValueError(f"Bilinmeyen motor: {name}")
