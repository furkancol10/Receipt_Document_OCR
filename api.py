"""Fiş OCR web API'si (FastAPI).

    POST /v1/fis   bir ya da birden fazla fiş fotoğrafı (multipart, alan adı "dosyalar") -> JSON
    GET  /saglik   durum kontrolü (anahtar gerekmez)
    GET  /docs     etkileşimli API belgesi

Ayarlar (ortam değişkenleri):
    FISOCR_API_KEYS   virgülle ayrılmış API anahtarları (zorunlu; yoksa API başlamaz)
    FISOCR_MAX_MB     dosya başına en fazla MB (varsayılan 15)
    FISOCR_MAX_DOSYA  istek başına en fazla dosya (varsayılan 10)
    FISOCR_SIRA       aynı anda yüklenen + işlenen + bekleyen en fazla istek (varsayılan 8); aşılırsa 503
    FISOCR_SIRA_FOTO  işlenen + sırada bekleyen en fazla fotoğraf (varsayılan 6); aşılırsa 503. Bekleme süresini
                      sınırlar: 12 MP fotoğraf ~12 sn sürer, Cloudflare 100 sn'de yanıt gelmeyen isteği keser.
    FISOCR_BELLEK_MB  aynı anda kabul edilen isteklerin toplam boyutu (varsayılan 300); aşılırsa 503
    FISOCR_MAX_MP     görsel başına en fazla megapiksel (varsayılan 50); aşan görsel "hatalar"a yazılır

Güvenlik: anahtar, istek boyutu ve sıra, gövde okunmadan önce kontrol edilir (YuklemeKapisi); geçersiz istek
sunucu belleğine alınmaz.
Gizlilik: fotoğraflar bellekte işlenir ve saklanmaz; kayıtlara fiş içeriği yazılmaz. (Dosya sınırını aşan tek dosya,
reddedilmeden önce kısa süre geçici dosyaya düşebilir.)
Çalıştırma: uvicorn api:app --host 127.0.0.1 --port 8000
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import io
import logging
import os
import secrets
import time
import warnings

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError
from starlette.formparsers import MultiPartParser

from fis_ocr.json_out import build_json
from fis_ocr.ocr_engine import get_engine
from fis_ocr.pipeline import harmonize_firms, process_array
from fis_ocr.preprocess import ImageTooLarge, load_image

VERSION = "1.0"
MAX_MB = float(os.environ.get("FISOCR_MAX_MB", "15"))
MAX_BYTES = int(MAX_MB * 1024 * 1024)
MAX_FILES = int(os.environ.get("FISOCR_MAX_DOSYA", "10"))
QUEUE_MAX = int(os.environ.get("FISOCR_SIRA", "8"))
PHOTO_QUEUE_MAX = int(os.environ.get("FISOCR_SIRA_FOTO", "6"))
MEM_BUDGET = int(float(os.environ.get("FISOCR_BELLEK_MB", "300")) * 1024 * 1024)
MAX_PIXELS = int(float(os.environ.get("FISOCR_MAX_MP", "50")) * 1_000_000)
MAX_BODY = MAX_FILES * MAX_BYTES + 1024 * 1024  # + çok parçalı gövde başlıkları için pay

# Yüklemeler bu boyuta kadar bellekte tutulur (Starlette varsayılanı 1 MB'ı aşanı geçici dosyaya yazar)
MultiPartParser.spool_max_size = MAX_BYTES
# Piksel sınırı load_image'da açıkça uygulanıyor; Pillow'un kendi uyarısı kayıtları kirletmesin
warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)

log = logging.getLogger("fisocr.api")
if not log.handlers:  # uvicorn yalnızca kendi kayıtlarını yapılandırır; API kayıtları da görünsün (systemd journal)
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
_executor = ThreadPoolExecutor(max_workers=1)  # 2 çekirdekli sunucu: istekler sırayla; OCR motoru çekirdekleri kendisi kullanır
# aktif: yüklenen + işlenen + bekleyen istek; bayt: boyutları; foto: işlenen + sırada bekleyen fotoğraf
_state = {"engine": None, "aktif": 0, "bayt": 0, "foto": 0}


def _api_keys() -> set[str]:
    return {k.strip() for k in os.environ.get("FISOCR_API_KEYS", "").split(",") if k.strip()}


def _key_ok(key: bytes | None) -> bool:
    """Bayt karşılaştırması: ASCII dışı karakterli başlık 500 değil 401 döndürür; süre sabit (zamanlama saldırısı)."""
    return bool(key) and any(secrets.compare_digest(key, k.encode()) for k in _api_keys())


class YuklemeKapisi:
    """POST /v1/fis için gövde okunmadan önce çalışan kapı (saf ASGI ara katmanı).

    FastAPI, dosya parametresi için gövdeyi fonksiyondan önce ayrıştırır. Bu yüzden anahtar, boyut ve sıra
    kontrolleri burada, yalnızca başlıklara bakılarak yapılır; geçersiz istek belleğe hiç alınmaz.
    Content-Length zorunludur (411): boyutu bilinmeyen gövde kabul edilmez. Nginx gövdeyi tamponlayıp
    Content-Length ile ilettiği için gerçek istemciler etkilenmez.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/v1/fis":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])  # adlar küçük harf, bayt
        if not _key_ok(headers.get(b"x-api-key")):
            return await _reddet(scope, receive, send, 401, "Geçersiz ya da eksik API anahtarı (X-API-Key)")
        size = headers.get(b"content-length")
        if size is None or b"transfer-encoding" in headers or not size.isdigit():
            return await _reddet(scope, receive, send, 411, "İstek boyutu (Content-Length) belirtilmeli")
        size = int(size)
        if size > MAX_BODY:
            return await _reddet(scope, receive, send, 413,
                                 f"İstek çok büyük: en fazla {MAX_FILES} dosya x {MAX_MB:g} MB")
        if _state["aktif"] >= QUEUE_MAX or _state["bayt"] + size > MEM_BUDGET:
            return await _reddet(scope, receive, send, 503,
                                 "Sunucu şu an meşgul, lütfen birkaç saniye sonra tekrar deneyin", {"Retry-After": "5"})
        _state["aktif"] += 1
        _state["bayt"] += size
        try:
            await self.app(scope, receive, send)
        finally:
            _state["aktif"] -= 1
            _state["bayt"] -= size


async def _reddet(scope, receive, send, code, detail, headers=None):
    # HTTPException ile aynı biçim: {"detail": "..."}
    await JSONResponse({"detail": detail}, status_code=code, headers=headers)(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not _api_keys():
        raise RuntimeError("FISOCR_API_KEYS tanımlı değil: en az bir API anahtarı gerekli")
    _state["engine"] = get_engine()  # model bir kez yüklenir; ilk istek bekletilmez
    log.info("Fiş OCR API hazır (sürüm %s, sıra sınırı %d)", VERSION, QUEUE_MAX)
    yield
    _executor.shutdown(wait=False)


app = FastAPI(
    title="Fiş OCR API",
    version=VERSION,
    description="Fiş fotoğraflarından firma, VKN, tarih, oran bazında KDV matrahı/tutarı, toplam ve kart bilgisini "
                "JSON olarak döndürür. Her istekte `X-API-Key` başlığı gerekir.",
    lifespan=lifespan,
)
app.add_middleware(YuklemeKapisi)


def _process(items: list[tuple[str, bytes]], t_received: float):
    """İşçi iş parçacığında çalışır: fotoğrafları okur, JSON verisini üretir."""
    t_start = time.perf_counter()
    results, errors = [], []
    for name, data in items:
        try:
            img = load_image(io.BytesIO(data), MAX_PIXELS)
            results.extend(process_array(img, _state["engine"], name))
        except UnidentifiedImageError:
            errors.append({"dosya": name, "hata": "Görsel açılamadı (bozuk ya da desteklenmeyen dosya)"})
        except (ImageTooLarge, Image.DecompressionBombError):
            errors.append({"dosya": name, "hata": f"Görsel çözünürlüğü çok yüksek (en fazla {MAX_PIXELS / 1e6:g} MP)"})
        except Exception as e:  # tek dosyanın hatası isteği düşürmesin; içerik kayda yazılmaz
            log.warning("Görsel işlenemedi: %s", type(e).__name__)
            errors.append({"dosya": name, "hata": "Görsel işlenemedi"})
    harmonize_firms(results)
    return build_json(results, "api", len(items), errors), t_start - t_received, time.perf_counter() - t_start


@app.get("/")
def kok():
    return {"ad": "Fiş OCR API", "surum": VERSION, "belge": "/docs"}


@app.get("/saglik")
def saglik():
    return {"durum": "ok", "surum": VERSION, "aktif_istek": _state["aktif"], "sira_siniri": QUEUE_MAX,
            "bekleyen_foto": _state["foto"], "foto_sira_siniri": PHOTO_QUEUE_MAX}


@app.post("/v1/fis")
async def fis_oku(
    dosyalar: list[UploadFile] = File(..., description="Fiş fotoğrafları (JPG, PNG, HEIC, ...)"),
    x_api_key: str | None = Header(None),  # noqa: ARG001  yalnızca /docs'ta görünsün diye; kontrol YuklemeKapisi'nda
):
    """Fiş fotoğraflarını okur. Yanıt, komut satırı sürümüyle aynı JSON biçimindedir; ayrıca sırada bekleme ve
    işlem süreleri (saniye) eklenir."""
    # Anahtar, toplam boyut ve sıra YuklemeKapisi'nda (gövde okunmadan) kontrol edildi
    if len(dosyalar) > MAX_FILES:
        raise HTTPException(400, f"Bir istekte en fazla {MAX_FILES} dosya gönderilebilir")

    t_received = time.perf_counter()
    items = []
    for f in dosyalar:
        data = await f.read()
        await f.close()  # yükleme tamponunu hemen bırak; veri yalnızca bir kez bellekte kalsın
        if len(data) > MAX_BYTES:
            raise HTTPException(413, f"{f.filename}: dosya {MAX_MB:g} MB sınırını aşıyor")
        items.append((f.filename or "dosya", data))
    # Sıra fotoğraf sayısıyla sınırlı: istek sayısı yetmez, 6 fotoğraflı istekler beklemeyi çok uzatır.
    # Sıra boşsa istek her zaman kabul edilir (MAX_FILES > PHOTO_QUEUE_MAX olsa da).
    if _state["foto"] and _state["foto"] + len(items) > PHOTO_QUEUE_MAX:
        raise HTTPException(503, "Sunucu şu an meşgul, lütfen birkaç saniye sonra tekrar deneyin",
                            headers={"Retry-After": "5"})
    _state["foto"] += len(items)
    try:
        loop = asyncio.get_running_loop()
        data, wait, proc = await loop.run_in_executor(_executor, _process, items, t_received)
    finally:
        _state["foto"] -= len(items)

    data["sira_bekleme_sn"] = round(wait, 3)
    data["islem_suresi_sn"] = round(proc, 3)
    log.info("istek: %d dosya, %d fiş, %d hata, bekleme %.2f sn, işlem %.2f sn",
             data["gorsel_sayisi"], data["fis_sayisi"], len(data["hatalar"]), wait, proc)
    return JSONResponse(data, headers={"X-Islem-Suresi": f"{proc:.3f}"})
