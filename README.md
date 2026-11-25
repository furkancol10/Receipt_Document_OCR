# Fiş OCR

Market ve restoran fişi fotoğraflarından firma, VKN, tarih, KDV dağılımı ve toplamı okuyup JSON olarak verir.
Tamamen yerel ve CPU üzerinde çalışır. Bulut servisi ya da LLM kullanmaz: metni RapidOCR okur, alanları kurallar (regex) çıkarır.

Program emin olmadığı fişi sessizce yazmaz. KDV tutarlarının toplamı `TOPKDV` satırıyla, oran bazındaki toplamlar da genel toplamla tutuyorsa fiş `OK` olur. Tutmuyorsa `KONTROL_ET` olarak işaretlenir.

## Kurulum

Python **3.12 ya da altı** gerekir. `rapidocr-onnxruntime==1.4.4` Python 3.13 ve üstünde kurulmaz.

```
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt        # Windows: .venv\Scripts\python
```

API için `requirements.txt` yerine `requirements-api.txt` kullanın, ikisini aynı venv'e kurmayın (ekranı olmayan sunucuda `opencv-python-headless` gelir).

## Komut satırı

Önce venv'i etkinleştirin (`source .venv/bin/activate`, Windows: `.venv\Scripts\activate`). `fisler/` klasörünü kendi fiş fotoğraflarınızla siz oluşturursunuz, depoda örnek yoktur.

```
python main.py fisler/                   # klasördeki tüm fotoğraflar -> fisler.json
python main.py fis.jpg -o sonuc.json     # tek görsel
python main.py fisler/ -o - > sonuc.json # JSON'u ekrana yaz, ilerleme stderr'de
python main.py --otomatik                # Fisler/ klasörünü oku, Sonuclar/ altına tarihli JSON yaz,
                                         # okunanları Fisler/islendi/ altına taşı
```

Desteklenen biçimler: JPG, PNG, HEIC ve benzerleri. Bir görselde birden fazla fiş varsa ayrı ayrı okunur.

## Çıktı

```json
{
  "gorsel_sayisi": 1, "fis_sayisi": 1,
  "durum_ozeti": {"OK": 1},
  "fisler": [{
    "dosya": "fis.jpg", "durum": "OK", "notlar": [],
    "firma": "...", "vkn": "...", "tarih": "2024-05-12", "saat": "11:49", "fis_no": "0044",
    "kdv": [{"oran": 10, "matrah": 549.23, "kdv": 54.92, "toplam": 604.15}],
    "toplam_matrah": 549.23, "toplam_kdv": 54.92, "genel_toplam": 604.15,
    "odeme": "KART", "kart_son4": "5033", "banka": null
  }]
}
```

`durum`: `OK`, `DUZELTILDI`, `KONTROL_ET`, `EKSIK` ya da `SLIP` (KDV bilgisi olmayan POS slibi gibi belgeler).
Eksik değerler `null`, tutarlar sayı, tarih ISO biçimindedir.

## API

```
pip install -r requirements-api.txt
export FISOCR_API_KEYS=anahtar1,anahtar2          # zorunlu; yoksa API başlamaz
uvicorn api:app --host 127.0.0.1 --port 8000
```

```
curl -H "X-API-Key: anahtar1" -F "dosyalar=@fis.jpg" http://127.0.0.1:8000/v1/fis
```

- `POST /v1/fis`: bir ya da birden fazla fotoğraf (alan adı `dosyalar`), her istekte `X-API-Key` başlığı
- `GET /saglik`: durum kontrolü, anahtar gerekmez
- `GET /docs`: etkileşimli API belgesi

Sınırlar ortam değişkenleriyle ayarlanır (`FISOCR_MAX_MB`, `FISOCR_MAX_DOSYA`, `FISOCR_SIRA`, `FISOCR_BELLEK_MB`, `FISOCR_MAX_MP`); açıklamaları `api.py` başındadır.
Fotoğraflar bellekte işlenir ve saklanmaz, kayıtlara fiş içeriği yazılmaz.

## Ayarlar

Belge tipine özel her şey `configs/vergi-fisi.yaml` içindedir: etiket kuralları (`TOPLAM`, `TOPKDV` vb.), geçerli KDV oranları, tolerans ve eşikler, bilinen zincirler, bankalar ve kart programları. Parser bu dosyayı açılışta okur. Kod içinde bu değerler yoktur.

- `sutunlar.json`: Excel sütun düzeni. Dosya yoksa varsayılan kullanılır.
- `firmalar.json` (isteğe bağlı, depoda yok): `{"VKN": "Unvan"}` biçiminde bir sözlük. Çalışma klasörüne koyarsanız, fişte VKN bulunduğunda firma adı bu unvanla yazılır.

## Yapı

```
main.py            komut satırı
api.py             FastAPI sunucusu
configs/           belge tipine özel ayarlar
fis_ocr/
  preprocess.py    döndürme ve büyütme
  ocr_engine.py    RapidOCR (ONNX Runtime, CPU)
  segment.py       tek görselde birden fazla fişi ayırma
  lines.py         OCR kutularını satırlara birleştirme
  parser.py        alan çıkarımı ve çapraz doğrulama
  pipeline.py      adımları birleştirir
  json_out.py      JSON çıktısı
  excel.py         Excel yazıcı
```
