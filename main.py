"""Fiş fotoğraflarını okuyup tek bir JSON dosyasına yazar.

Kullanım:
    python main.py --otomatik [--klasor ANA_KLASÖR]   (oku.bat / oku.command bunu çalıştırır)
        Ana klasördeki (varsayılan: program klasörü) Fisler klasörünü okur, sonucu
        Sonuclar/sonuc_<tarih_saat>.json dosyasına yazar, okunan fotoğrafları Fisler/islendi/<tarih_saat>/
        klasörüne taşır.
    python main.py <klasör veya görsel> [-o fisler.json] [--arsiv KLASÖR]
    python main.py <klasör> -o -              (JSON'u ekrana yazar; ilerleme mesajları stderr'e gider)
"""
import argparse
from collections import Counter
from datetime import datetime
from pathlib import Path
import shutil
import sys
import time

from PIL import UnidentifiedImageError

from fis_ocr.json_out import STATUS_CODES, build_json, write_json
from fis_ocr.ocr_engine import get_engine
from fis_ocr.pipeline import IMAGE_EXTS, harmonize_firms, iter_images, process_image

# --otomatik için varsayılan ana klasör (--klasor ile değişir). Derlenmiş (Mac) sürümde program
# FisOCR/program/ içinde durur; ana klasör onun bir üstüdür.
APP_DIR = (Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent)
IGNORED = {"thumbs.db", "desktop.ini", ".ds_store"}  # sistem dosyaları: uyarı verme
NO_IMAGES = 2  # çıkış kodu: okunacak fotoğraf yok (oku.bat sonuç klasörünü açmaz)


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def move_unique(src: Path, dest_dir: Path) -> Path:
    """Dosyayı klasöre taşır; aynı adda dosya varsa sonuna (2), (3)... ekler."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / src.name
    n = 2
    while target.exists():
        target = dest_dir / f"{src.stem} ({n}){src.suffix}"
        n += 1
    shutil.move(str(src), str(target))
    return target


def main():
    # Mesajlar dosyaya/başka programa yönlendirilince de Türkçe karakterler bozulmasın
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Fiş fotoğraflarını okuyup tek bir JSON dosyasına yazar.")
    ap.add_argument("src", nargs="?", help="Fiş fotoğraflarının bulunduğu klasör ya da tek bir görsel")
    ap.add_argument("-o", "--out", help="Çıktı dosyası (varsayılan: fisler.json; - = ekrana)")
    ap.add_argument("--arsiv", help="Okunan fotoğrafları JSON yazıldıktan sonra bu klasöre taşı")
    ap.add_argument("--otomatik", action="store_true",
                    help="Fisler klasörünü oku, Sonuclar klasörüne tarihli JSON yaz, okunanları Fisler/islendi "
                         "altına taşı")
    ap.add_argument("--klasor", help="--otomatik için ana klasör (Fisler ve Sonuclar burada; varsayılan: program "
                                     "klasörü)")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    inbox = Path(args.klasor or APP_DIR) / "Fisler"  # kullanıcı fotoğrafları buraya atar
    if args.otomatik:
        results_dir = inbox.parent / "Sonuclar"
        inbox.mkdir(exist_ok=True)
        results_dir.mkdir(exist_ok=True)
        args.src = str(inbox)
        args.out = str(results_dir / f"sonuc_{stamp}.json")
        args.arsiv = str(inbox / "islendi" / stamp)
    elif not args.src:
        ap.error("klasör ya da görsel belirtin (ya da --otomatik kullanın)")
    args.out = args.out or "fisler.json"

    paths = list(iter_images(args.src))
    src = Path(args.src)
    if src.is_dir():  # desteklenmeyen dosyaları sessizce atlama, kullanıcıya söyle (ör. .pdf)
        skipped = Counter(f.suffix.lower() or "(uzantısız)" for f in src.iterdir()
                          if f.is_file() and f.suffix.lower() not in IMAGE_EXTS and f.name.lower() not in IGNORED)
        if skipped:
            log("Uyarı: desteklenmeyen biçimdeki dosyalar atlandı: "
                + ", ".join(f"{n} {ext}" for ext, n in skipped.most_common())
                + " (desteklenen: " + ", ".join(sorted(IMAGE_EXTS)) + ")")
    if not paths:
        if args.otomatik:
            log(f"{inbox} klasöründe okunacak yeni fotoğraf yok. Fotoğrafları bu klasöre atıp tekrar çalıştırın.")
            sys.exit(NO_IMAGES)
        sys.exit(f"Görsel bulunamadı: {args.src}")
    log(f"{len(paths)} görsel bulundu.")

    t0 = time.perf_counter()
    engine = get_engine()
    results, errors, failed = [], [], []
    for i, path in enumerate(paths, 1):
        try:
            res_list = process_image(path, engine)
        except Exception as e:  # bozuk/okunamayan görsel tüm işi durdurmasın
            msg = ("Görsel açılamadı (bozuk ya da desteklenmeyen dosya)" if isinstance(e, UnidentifiedImageError)
                   else str(e) or type(e).__name__)
            errors.append({"dosya": path.name, "hata": msg})
            failed.append(path)
            log(f"[{i}/{len(paths)}] {path.name}: HATA - {msg}")
            continue
        for res in res_list:
            r = res.receipt
            fmt = lambda v: "-" if v is None else f"{v:.2f}"
            log(f"[{i}/{len(paths)}] {res.file} #{res.index}: {STATUS_CODES.get(r.kontrol, r.kontrol)} | "
                f"{r.firma or '-'} | toplam={fmt(r.toplam)} kdv={fmt(r.topkdv)} | {res.seconds:.1f} sn")
            results.append(res)
    harmonize_firms(results)

    data = build_json(results, str(args.src), len(paths), errors)
    if args.arsiv:
        data["arsiv_klasoru"] = str(args.arsiv)
    try:
        write_json(data, args.out)
    except PermissionError:
        sys.exit(f"{args.out} yazılamadı: dosya başka bir programda açık olabilir. Fotoğraflar taşınmadı.")

    # Fotoğraflar yalnızca JSON başarıyla yazıldıktan sonra taşınır (veri kaybı olmasın)
    if args.arsiv:
        arsiv = Path(args.arsiv)
        for path in paths:
            move_unique(path, arsiv / "hatali" if path in failed else arsiv)

    ozet = ", ".join(f"{k}: {v}" for k, v in Counter(f["durum"] for f in data["fisler"]).most_common())
    log(f"\nToplam {len(paths)} görsel -> {len(results)} fiş ({ozet}), {len(errors)} hata. "
        f"Süre: {time.perf_counter() - t0:.0f} sn")
    if args.out != "-":
        log(f"Sonuç dosyası: {args.out}")
    if args.arsiv:
        log(f"Okunan fotoğraflar taşındı: {args.arsiv}")
        if failed:
            log(f"Açılamayan {len(failed)} dosya: {Path(args.arsiv) / 'hatali'}")


if __name__ == "__main__":
    main()
