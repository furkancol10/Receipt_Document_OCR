"""OCR kutularını satırlara birleştirir (eğiklik düzeltmeli)."""
from dataclasses import dataclass, field
import math
import statistics

from .ocr_engine import Box


@dataclass
class Line:
    boxes: list[Box] = field(default_factory=list)
    y: float = 0.0  # eğiklik düzeltilmiş dikey konum

    @property
    def text(self):
        return " ".join(b.text for b in self.boxes)


def estimate_skew(boxes: list[Box]) -> float:
    """Geniş kutuların üst kenar açılarının medyanı."""
    angles = [b.angle for b in boxes if b.w > 2.5 * b.h and abs(b.angle) < 0.3]
    return statistics.median(angles) if angles else 0.0


def _satir_tol() -> float:
    """OCR kutularını aynı satıra almak için ortanca yükseklik çarpanı (configs/vergi-fisi.yaml)."""
    from . import parser  # döngüsel içe aktarımı önlemek için burada
    return parser._TH["satir_birlestirme"]


def group_lines(boxes: list[Box]) -> list[Line]:
    if not boxes:
        return []
    a = estimate_skew(boxes)
    sin_a, cos_a = math.sin(a), math.cos(a)
    # Görseli -a kadar döndürmüş gibi y' = -x*sin + y*cos
    items = sorted(((-b.cx * sin_a + b.cy * cos_a, b) for b in boxes), key=lambda t: t[0])
    med_h = statistics.median(b.h for b in boxes)
    tol = _satir_tol() * med_h

    lines: list[Line] = []
    for yy, b in items:
        if lines and abs(yy - lines[-1].y) <= tol:
            ln = lines[-1]
            n = len(ln.boxes)
            ln.boxes.append(b)
            ln.y = (ln.y * n + yy) / (n + 1)
        else:
            lines.append(Line([b], yy))
    for ln in lines:
        ln.boxes.sort(key=lambda b: b.cx)
    return lines
