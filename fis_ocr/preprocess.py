"""Görsel yükleme, boyut ayarı ve yön düzeltme."""
import os
import re
import statistics

import cv2
import numpy as np
from PIL import Image, ImageOps

from .lines import group_lines

try:  # iPhone HEIC/HEIF desteği (pi-heif: sadece okuma)
    from pi_heif import register_heif_opener
    register_heif_opener()
except ImportError:  # kütüphane yoksa HEIC dosyaları açılamaz, diğer biçimler etkilenmez
    pass

MIN_LONG_SIDE = 1000  # daha küçük görseller büyütülür
# Daha büyük görseller okumadan önce küçültülür (yalnızca bellekteki çalışma kopyası; asıl dosyaya dokunulmaz).
# 12 MP telefon fotoğrafında OCR süresini belirgin kısaltır. 0 = küçültme yok.
MAX_LONG_SIDE = int(os.environ.get("FISOCR_MAX_KENAR", "0"))

_AMOUNT_RE = re.compile(r"\d[.,]\d{2}(?!\d)")
_WORD_RE = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü]{4,}")


class ImageTooLarge(ValueError):
    """Görselin piksel sayısı izin verilen sınırı aşıyor."""


def load_image(path, max_pixels: int = 0) -> np.ndarray:
    """Türkçe karakterli yollarda da çalışır, EXIF yönünü uygular.
    max_pixels > 0 ise daha büyük görseller açılmadan (belleğe açılmadan önce, başlıktan) reddedilir."""
    im = Image.open(path)  # tembel: yalnızca başlık okunur, pikseller henüz açılmaz
    if max_pixels and im.width * im.height > max_pixels:
        raise ImageTooLarge(f"{im.width}x{im.height}")
    im = ImageOps.exif_transpose(im).convert("RGB")
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def fit_size(img: np.ndarray):
    """Uzun kenarı [MIN_LONG_SIDE, MAX_LONG_SIDE] aralığına getirir. Dönüş: (görsel, ölçek = yeni/eski)."""
    long_side = max(img.shape[:2])
    if long_side < MIN_LONG_SIDE:
        s = MIN_LONG_SIDE / long_side
        return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC), s
    if MAX_LONG_SIDE and long_side > MAX_LONG_SIDE:
        s = MAX_LONG_SIDE / long_side
        return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), s
    return img, 1.0


def upscale(img: np.ndarray) -> np.ndarray:
    return fit_size(img)[0]


_ROT_CODES = {"90cw": cv2.ROTATE_90_CLOCKWISE, "90ccw": cv2.ROTATE_90_COUNTERCLOCKWISE, "180": cv2.ROTATE_180}


def apply_rotation(img: np.ndarray, rot: str) -> np.ndarray:
    """ocr_oriented'ın döndürdüğü dönüşü ('90cw', '180', '90ccw+180', ...) başka bir görsele uygular."""
    for part in rot.split("+"):
        if part in _ROT_CODES:
            img = cv2.rotate(img, _ROT_CODES[part])
    return img


def _split(boxes):
    amounts = [b for b in boxes if _AMOUNT_RE.search(b.text)]
    labels = [b for b in boxes if _WORD_RE.search(b.text) and not _AMOUNT_RE.search(b.text)]
    return amounts, labels


def ocr_oriented(engine, img):
    """OCR'ı çalıştırır. Fiş 90/180 derece dönükse görseli çevirip tekrar okur.

    Yön, tutarların (sağ sütun) etiketlere göre konumundan bulunur:
    dik fişte tutarlar etiketlerin sağındadır.
    Dönüş: (boxes, kullanılan görsel, uygulanan dönüş adı)
    """
    boxes = engine(img)
    rot = "0"
    long_boxes = [b for b in boxes if len(b.text) >= 4]
    tall = sum(1 for b in long_boxes if b.h > 1.3 * b.w)
    if long_boxes and tall / len(long_boxes) > 0.5:
        amounts, labels = _split(boxes)
        if amounts and labels:
            ay = statistics.median(b.cy for b in amounts)
            ly = statistics.median(b.cy for b in labels)
            code, rot = (cv2.ROTATE_90_COUNTERCLOCKWISE, "90ccw") if ay > ly else (cv2.ROTATE_90_CLOCKWISE, "90cw")
        else:
            code, rot = cv2.ROTATE_90_CLOCKWISE, "90cw"
        img = cv2.rotate(img, code)
        boxes = engine(img)

    if _upside_down(boxes):
        img = cv2.rotate(img, cv2.ROTATE_180)
        boxes = engine(img)
        rot = rot + "+180" if rot != "0" else "180"
    return boxes, img, rot


def _upside_down(boxes) -> bool:
    """Dik fişte tutar satırın sağ ucundadır ('TOPLAM *631,51'). Çoğu satırda
    tutar sol uçtaysa fiş ters çevrilmiştir. Satır bazlı bakıldığı için yan yana
    birden fazla fişte de çalışır."""
    right = left = 0
    for ln in group_lines(boxes):
        if len(ln.boxes) < 2:
            continue
        first = bool(_AMOUNT_RE.search(ln.boxes[0].text))
        last = bool(_AMOUNT_RE.search(ln.boxes[-1].text))
        if last and not first:
            right += 1
        elif first and not last:
            left += 1
    return left >= 3 and left > 1.5 * right
