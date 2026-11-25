"""Görsel → fiş listesi: yükleme, yön düzeltme, OCR, fiş ayırma ve alan çıkarımı."""
from dataclasses import dataclass
from pathlib import Path
import time

from .lines import group_lines
from .parser import Receipt, parse
from .preprocess import apply_rotation, fit_size, load_image, ocr_oriented
from .segment import split_boxes

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif"}


@dataclass
class Result:
    file: str
    index: int  # görseldeki fiş sırası (1'den)
    receipt: Receipt
    seconds: float  # görselin toplam süresi / görseldeki fiş sayısı
    rotation: str


def _crop_group(img, group, scale=1.0, pad_ratio=0.03):
    """Kutu grubunun bölgesini keser. scale: kutu koordinatlarından img koordinatlarına çarpan."""
    H, W = img.shape[:2]
    x0, y0 = min(b.x0 for b in group) * scale, min(b.y0 for b in group) * scale
    x1, y1 = max(b.x1 for b in group) * scale, max(b.y1 for b in group) * scale
    p = int(max(x1 - x0, y1 - y0) * pad_ratio)
    return img[max(0, int(y0) - p): min(H, int(y1) + p), max(0, int(x0) - p): min(W, int(x1) + p)]


def process_array(img, engine, name="") -> list[Result]:
    t0 = time.perf_counter()
    work, scale = fit_size(img)
    boxes, _, rot = ocr_oriented(engine, work)
    groups = split_boxes(boxes)
    if len(groups) > 1:
        # Birden fazla fiş: her fişi orijinal çözünürlükteki görselden kesip kendi başına yeniden oku
        full = apply_rotation(img, rot)
        groups = [engine(fit_size(_crop_group(full, g, 1 / scale))[0]) for g in groups]
    receipts = [parse(group_lines(g)) for g in groups]
    per = (time.perf_counter() - t0) / len(receipts)
    return [Result(name, i, rec, per, rot) for i, rec in enumerate(receipts, 1)]


def process_image(path, engine) -> list[Result]:
    t0 = time.perf_counter()
    img = load_image(path)
    results = process_array(img, engine, Path(path).name)
    per = (time.perf_counter() - t0) / len(results)
    for r in results:
        r.seconds = per
    return results


def harmonize_firms(results: list[Result]):
    """Aynı VKN'li fişlerde firma adını tek yazıma getirir (en sık görülen, eşitlikte en uzun).
    OCR aynı firmayı farklı okuyabilir: 'BIM BIRLESIK MAGAZALAR A.S' / 'BIN BIRLESIK...'.
    firmalar.json'daki unvan zaten parser'da önceliklidir."""
    by_vkn = {}
    for r in results:
        if r.receipt.vkn and r.receipt.firma:
            by_vkn.setdefault(r.receipt.vkn, []).append(r.receipt.firma)
    for r in results:
        names = by_vkn.get(r.receipt.vkn)
        if names:
            r.receipt.firma = max(set(names), key=lambda n: (names.count(n), len(n)))


def iter_images(src):
    p = Path(src)
    if p.is_file():
        yield p
        return
    for f in sorted(p.iterdir()):
        if f.suffix.lower() in IMAGE_EXTS:
            yield f
