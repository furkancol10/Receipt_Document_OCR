"""Sonuçları tek bir JSON dosyasına yazar (başka yazılımların okuması için).

Alan adları ve durum kodları ASCII; tarih ISO (YYYY-AA-GG); eksik değerler null; tutarlar sayı.
"""
from collections import Counter
from datetime import datetime
import json
import sys

# İç durum adı -> JSON kodu
STATUS_CODES = {"OK": "OK", "DÜZELTİLDİ": "DUZELTILDI", "KONTROL ET": "KONTROL_ET", "EKSİK": "EKSIK", "SLİP": "SLIP"}


def receipt_to_dict(res) -> dict:
    r = res.receipt
    return {
        "dosya": res.file,
        "fis_sirasi": res.index,  # aynı görselde birden fazla fiş varsa 1, 2, ...
        "durum": STATUS_CODES.get(r.kontrol, r.kontrol),
        "notlar": r.notlar,
        "firma": r.firma,
        "vkn": r.vkn,
        "tarih": r.tarih.isoformat() if r.tarih else None,
        "saat": r.saat,
        "fis_no": r.fis_no,
        "kdv": [{"oran": k.rate, "matrah": k.matrah, "kdv": k.kdv, "toplam": k.total} for k in r.kdv_rows],
        "toplam_matrah": r.toplam_matrah,
        "toplam_kdv": r.topkdv,
        "genel_toplam": r.toplam,
        "odeme": {"NAKİT": "NAKIT"}.get(r.odeme, r.odeme),
        "kart_son4": r.kart_son4,
        "banka": r.banka,
    }


def build_json(results, source: str, n_images: int, errors: list[dict]) -> dict:
    fisler = [receipt_to_dict(res) for res in results]
    return {
        "olusturma_zamani": datetime.now().isoformat(timespec="seconds"),
        "kaynak": source,
        "gorsel_sayisi": n_images,
        "fis_sayisi": len(fisler),
        "durum_ozeti": dict(Counter(f["durum"] for f in fisler)),
        "hatalar": errors,  # okunamayan görseller: [{"dosya": ..., "hata": ...}]
        "fisler": fisler,
    }


def write_json(data: dict, path):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if str(path) == "-":
        # Windows'ta stdout sistem kod sayfasını kullanır; okuyan program için her zaman UTF-8 yaz
        sys.stdout.buffer.write((text + "\n").encode("utf-8"))
        sys.stdout.flush()
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
