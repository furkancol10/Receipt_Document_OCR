"""Excel sütun ayarları (sutunlar.json). Arayüz bu dosyayı düzenler, excel.py okur."""
import copy
import json
import os
from pathlib import Path
import sys

# Kullanılabilir tüm alanlar. "goster": false olanlar varsayılan olarak gizli.
# "kdv_oranlari" özel bir gruptur: her oran için "Matrah %r" ve "KDV %r" sütunlarına açılır.
DEFAULT = {
    "sutunlar": [
        {"alan": "tarih", "baslik": "Tarih", "goster": True},
        {"alan": "fis_no", "baslik": "Fiş No", "goster": True},
        {"alan": "firma", "baslik": "Firma Unvanı", "goster": True},
        {"alan": "vkn", "baslik": "VKN", "goster": True},
        {"alan": "kdv_oranlari", "baslik": "Matrah %{oran} | KDV %{oran}", "goster": True},
        {"alan": "kdvsiz", "baslik": "KDV'siz Tutar (%0)", "goster": True},
        {"alan": "toplam_matrah", "baslik": "Toplam Matrah", "goster": False},
        {"alan": "topkdv", "baslik": "Toplam KDV", "goster": True},
        {"alan": "toplam", "baslik": "Genel Toplam", "goster": True},
        {"alan": "kart_son4", "baslik": "Kart Son 4", "goster": True},
        {"alan": "banka", "baslik": "Banka", "goster": True},
        {"alan": "odeme", "baslik": "Ödeme", "goster": False},
        {"alan": "saat", "baslik": "Saat", "goster": False},
        {"alan": "kontrol", "baslik": "Kontrol", "goster": True},
        {"alan": "notlar", "baslik": "Notlar", "goster": False},
        {"alan": "dosya", "baslik": "Dosya", "goster": False},
    ],
    "kdv_oranlari": [1, 10, 20],  # her zaman sütunu olan oranlar; fişte başka oran varsa otomatik eklenir
    "toplam_satiri": True,
    "tarih_formati": "DD.MM.YYYY",
}

FILE_NAME = "sutunlar.json"


def config_path() -> Path:
    """Paketlenmiş exe'de %APPDATA%\\FisOCR (Program Files yazılamaz), geliştirmede proje kökü."""
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("APPDATA", Path.home())) / "FisOCR" / FILE_NAME
    return Path(__file__).resolve().parent.parent / FILE_NAME


def load_config(path=None) -> dict:
    p = Path(path) if path else config_path()
    cfg = copy.deepcopy(DEFAULT)
    if not p.exists():
        return cfg
    user = json.loads(p.read_text(encoding="utf-8"))
    cfg.update({k: v for k, v in user.items() if k in DEFAULT})
    # Yeni sürümde eklenen alanlar kullanıcı dosyasında yoksa gizli olarak sona ekle
    known = {c["alan"] for c in cfg["sutunlar"]}
    for c in DEFAULT["sutunlar"]:
        if c["alan"] not in known:
            cfg["sutunlar"].append({**c, "goster": False})
    return cfg


def save_config(cfg: dict, path=None):
    p = Path(path) if path else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- belge tipi ayarları (parser)
BELGE_CONFIG_NAME = "configs/vergi-fisi.yaml"
BELGE_CONFIG_PATH = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / BELGE_CONFIG_NAME


def load_belge_config(path=None) -> dict:
    """Belge/müşteri tipine özel parser ayarları (etiket regex'leri, markalar, bankalar, oranlar, eşikler).
    path verilmezse configs/vergi-fisi.yaml."""
    import yaml  # PyYAML
    p = Path(path) if path else BELGE_CONFIG_PATH
    return yaml.safe_load(p.read_text(encoding="utf-8"))
