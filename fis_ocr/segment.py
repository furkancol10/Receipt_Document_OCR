"""Tek görseldeki birden fazla fişi OCR kutularından ayırır.

Fişler yazı kutularının yatay kümelenmesiyle bulunur: yan yana duran fişlerin arasında yazı
olmayan bir boşluk vardır. Renge dayalı ayırmanın aksine beyaz arka planlardan (kağıt, kumaş,
poşet dosya) etkilenmez. Dikey bölme yapılmaz; tek bir fişin QR kodu ya da slip bölümü gibi
boşluklarla parçalanmasını önlemek için.
"""
import re
import statistics

from .ocr_engine import Box

_AMOUNT_RE = re.compile(r"\d[.,]\d{2}(?!\d)")
MIN_BOXES = 8  # bir grubun fiş sayılması için en az kutu


def _clusters_x(boxes: list[Box], gap: float) -> list[list[Box]]:
    items = sorted(boxes, key=lambda b: b.x0)
    groups, cur, right = [], [], None
    for b in items:
        if cur and b.x0 > right + gap:
            groups.append(cur)
            cur, right = [], None
        cur.append(b)
        right = b.x1 if right is None else max(right, b.x1)
    if cur:
        groups.append(cur)
    return groups


def _is_receipt(group: list[Box]) -> bool:
    return len(group) >= MIN_BOXES and any(_AMOUNT_RE.search(b.text) for b in group)


def split_boxes(boxes: list[Box]) -> list[list[Box]]:
    """Kutuları fişlere böler. Fiş sayılmayan gruplar (arka plandaki yazılar) atılır.

    Hiçbir grup fiş şartını sağlamazsa tüm kutular tek fiş olarak döner.
    """
    if not boxes:
        return [boxes]
    med_h = statistics.median(b.h for b in boxes)
    groups = _clusters_x(boxes, gap=2.5 * med_h)
    receipts = [g for g in groups if _is_receipt(g)]
    if not receipts:
        return [boxes]
    return receipts
