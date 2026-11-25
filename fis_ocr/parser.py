"""Kural tabanlı (regex) alan çıkarımı + aritmetik tutarlılık kontrolü."""
from dataclasses import dataclass, field
from datetime import date
import itertools
import json
from pathlib import Path
import re
import sys

from .config import load_belge_config
from .lines import Line

# Belge tipine özel sabitler configs/vergi-fisi.yaml'dan gelir (configure() ile yüklenir, dosyanın sonunda).
RATES: tuple = ()
TOL: float = 0.0
KNOWN_BRANDS: list = []
BANKS: list = []
CARD_PROGRAMS: list = []
_TH: dict = {}
_RULES: dict = {}
_KDV_BASLIK = _KDV_BITIS = _URUN_TABLO_SONU = _URUN_ATLA = _SLIP_TUTAR = _SLIP_TUTAR_HARIC = None
_KDV_TUTAR_SUTUNU = _KDV_TOPLAM_SUTUNU = ""
_EARSIV_SUTUNU: list = []
_TABLO_ORANLARI: tuple = ()

_TR = str.maketrans("İıŞşĞğÜüÖöÇçi", "IISSGGUUOOCCI")

def _load_vkn_map():
    """firmalar.json: {"VKN": "Unvan"}. Kullanıcı kendi tedarikçilerini ekleyebilir."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for p in (Path.cwd() / "firmalar.json", base / "firmalar.json"):
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return {}


VKN_MAP = _load_vkn_map()

_AMOUNT_RE = re.compile(r"(-?)(\d{1,3}(?:[.,]\d{3})+|\d+)[.,](\d{2})(?!\d)")
_RATE_RE = re.compile(r"[%$]\s*[:.]?\s*([\dO]{1,2})(?![\dA-Z])")  # "%1", "%01", "% :1", "%2O"


def norm(s: str) -> str:
    return s.translate(_TR).upper()


def compact(s: str) -> str:
    return re.sub(r"[\s'’`]", "", norm(s))


_STAR_SPACE_RE = re.compile(r"[*X#￥]\s*(-?)(\d{1,6})\s(\d{2})$")


def parse_amount_alt(text: str):
    """Tutar + alternatif okuma.

    '*1.234,56' / 'x631,51' / '*-56,54' / '55,OO' / 'x37 90' -> (değer, alt).
    alt: tutarın önünde işaret yoksa ilk rakamı atılmış değer; fişlerdeki '*' işareti
    sık sık 1/8 olarak okunur ('*40,00' -> '140,00'). Bulamazsa (None, None).
    """
    t = norm(text).strip()
    for _ in range(2):  # sayı içindeki O harfini 0 yap
        t = re.sub(r"(?<=[\d.,])O|O(?=[\d.,])", "0", t)
    m = _STAR_SPACE_RE.search(t)  # '*37 90': virgül boşluk okunmuş
    if m:
        val = float(f"{m.group(2)}.{m.group(3)}")
        return (-val if m.group(1) else val), None
    t = t.replace(" ", "")
    matches = list(_AMOUNT_RE.finditer(t))
    if not matches:
        return None, None
    m = matches[-1]
    whole = re.sub(r"[.,]", "", m.group(2))
    val = float(f"{whole}.{m.group(3)}")
    sign = -1 if m.group(1) else 1
    alt = None
    prefix = t[:m.start()]
    if len(whole) >= 2 and not m.group(1) and not re.search(r"[*X#￥]$", prefix):
        alt = float(f"{whole[1:]}.{m.group(3)}")
    return sign * val, alt


def parse_amount(text: str):
    return parse_amount_alt(text)[0]


def _is_rate_box(text):
    return bool(_RATE_RE.fullmatch(norm(text).strip()))


def line_amounts(line: Line):
    """Satırdaki (x, tutar, alternatif) listesi, soldan sağa."""
    out = []
    for b in line.boxes:
        if _is_rate_box(b.text):
            continue
        v, alt = parse_amount_alt(b.text)
        if v is not None:
            out.append((b.cx, v, alt))
    return out


def line_rate(line: Line):
    for b in line.boxes:
        m = _RATE_RE.search(norm(b.text))
        if m and int(m.group(1).replace("O", "0")) in RATES:
            return int(m.group(1).replace("O", "0"))
    return None


@dataclass
class KdvRow:
    rate: int | None
    kdv: float | None
    total: float | None  # KDV dahil
    total_alt: float | None = None

    @property
    def matrah(self):
        if self.total is None or self.kdv is None:
            return None
        return round(self.total - self.kdv, 2)


@dataclass
class Receipt:
    firma: str | None = None
    vkn: str | None = None
    tarih: date | None = None
    saat: str | None = None
    fis_no: str | None = None
    kdv_rows: list[KdvRow] = field(default_factory=list)
    topkdv: float | None = None
    toplam: float | None = None
    odeme: str | None = None
    kart_son4: str | None = None
    banka: str | None = None
    kontrol: str = ""
    notlar: list[str] = field(default_factory=list)
    raw_lines: list[str] = field(default_factory=list)

    @property
    def toplam_matrah(self):
        vals = [r.matrah for r in self.kdv_rows]
        if vals and all(v is not None for v in vals):
            return round(sum(vals), 2)
        if self.toplam is not None and self.topkdv is not None:
            return round(self.toplam - self.topkdv, 2)
        return None


# ---------------------------------------------------------------- alanlar

_COMPANY_TOKENS = ("A.S", "AS.", "LTD", "STI", "SAN", "TIC", "PAZ", "GIDA", "MAGAZA", "SIRKET", "ANONIM",
                   "LIMITED", "PETROL", "TURIZM", "INSAAT")
_STRONG_RE = re.compile(r"(?<![A-Z])(A\.\s?S|LTD|STI|ANONIM|LIMITED|SIRKETI?)(?![A-Z])")
# Firma adı olamayacak satırlar: başlık, adres, teşekkür vb.
_NOT_FIRMA = None  # configure() ile yüklenir


def _find_firma(lines: list[Line], full: str):
    """Üst kısımdaki satırlardan şirket eklerine (A.Ş., LTD, ŞTİ, SAN, TİC...) göre en yüksek puanlı olan."""
    top = lines[: max(6, int(len(lines) * 0.4))]
    best, best_score = None, 0
    for i, ln in enumerate(top):
        # Eğik fotoğrafta firma satırı adres satırıyla birleşebilir: kutular da tek tek aday
        cands = [ln.text] + ([b.text for b in ln.boxes] if len(ln.boxes) > 1 else [])
        for text in cands:
            c = compact(text)
            if len(re.findall(r"[A-Z]", c)) < 6 or re.search(r"MAH\.|CAD\.|SOK\.|NO:", c) \
                    or _AMOUNT_RE.search(text):  # ürün satırı ('MIGROS PLASTIK POSET %20 *0.25')
                continue
            tokens = {t for t in _COMPANY_TOKENS if t in c}
            # Güçlü ekler kelime olarak aranır: 'PLASTIK' içindeki 'STI' sayılmasın
            strong = bool(_STRONG_RE.search(norm(text))) or c.endswith(("A.S", "A.S."))
            score = len(tokens) + (2 if strong else 0)
            if score >= 2 and score > best_score:
                best, best_score, best_i = text.strip(), score, i
    if best:
        # Unvan iki satıra bölünmüşse ("IRMAKLAR GIDA" / "SAN.TIC.PAZ.LTD.STI.") önceki satırı ekle
        rest = re.sub(r"SAN|TIC|PAZ|LTD|STI|A\.?S|VE|SANAYI|TICARET|[^A-Z]", "", compact(best))
        if len(rest) < 4 and best_i > 0 and not _NOT_FIRMA.search(compact(top[best_i - 1].text)):
            best = f"{top[best_i - 1].text.strip()} {best}"
        return best
    full_c = compact(full)
    for pat, name in KNOWN_BRANDS:
        if re.search(pat, full_c):
            return name
    for ln in top:  # restoran vb.: en üstteki anlamlı yazı satırı (ürün/tutar/kasa satırı olmayan)
        c = compact(ln.text)
        if len(re.findall(r"[A-Z]", c)) >= 5 and not _NOT_FIRMA.search(c) and not line_amounts(ln) \
                and line_rate(ln) is None \
                and len(re.findall(r"\d", c)) < 4 and not re.search(r"KASA|SAAT|BELGE|ETTN|:\d", c):
            return ln.text.strip()
    return None


def _find_date(c: str):
    pats = [r"TAR[I1]H\W*(\d{2})[./-](\d{2})[./-](\d{4}|\d{2})", r"(\d{2})[./-](\d{2})[./-](\d{4})",
            r"(\d{4})-(\d{2})-(\d{2})"]
    for p in pats:
        for m in re.finditer(p, c):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if d > 1900:  # ISO: yıl-ay-gün
                d, y = y, d
            if y < 100:
                y += 2000
            try:
                return date(y, mo, d)
            except ValueError:
                continue
    return None


def _find_time(c: str):
    for m in re.finditer(r"SAA[TI1]\W*(\d{2})[:.]?(\d{2})", c):
        h, mi = int(m.group(1)), int(m.group(2))
        if h < 24 and mi < 60:
            return f"{h:02d}:{mi:02d}"
    return None


def _find_fis_no(c: str):
    # 'FIS NOCO38': rakam içindeki O/C harfleri 0 okunmuş
    m = re.search(r"F[I1T]S\W*N[O0]\W*([\dOC]{1,6})(?![A-Z])", c)
    if m and re.search(r"\d", m.group(1)):
        return re.sub(r"[OC]", "0", m.group(1))
    # 'FISNO TARIH:04/04/2024 :0090' (satırlar birleşmiş): aynı satırdaki tarih/saat dışı son numara
    for part in c.split("|"):
        if re.search(r"F[I1T]S\W*N[O0]", part):
            rest = re.sub(r"\d{2}[./-]\d{2}[./-]\d{2,4}|\d{2}:\d{2}(:\d{2})?", "", part)
            nums = re.findall(r"(?<!\d)(\d{1,6})(?!\d)", rest)
            if nums:
                return nums[-1]
    return None


_VKN_LABEL_RE = re.compile(r"\bV\.?\s?D\.?B?\b|\bVKN\b|\bV\.?\s?N[O0U]?\b|VERG[I1]|\bT\.?C\.?K\.?N\b|\bTC\s?VD")
_VKN_NUM_RE = re.compile(r"(?<!\d)(\d{10,11})(?!\d)")


def _find_vkn(c: str, lines: list[Line] = ()):
    for p in (r"V\.?D\.?B?\W*(\d{10,11})(?!\d)", r"VKN\W*(\d{10,11})(?!\d)", r"VERG[I1]N[O0]\W*(\d{10,11})(?!\d)",
              r"TCKN\W*(\d{11})(?!\d)"):
        m = re.search(p, c)
        if m:
            return m.group(1)
    # "V.D. Yenibosna V.N 0671142363", "ESENYURT VERGI DAIRESI 8850526950"
    for i, ln in enumerate(lines):
        if _VKN_LABEL_RE.search(norm(ln.text)):
            for t in (ln.text, lines[i + 1].text if i + 1 < len(lines) else ""):
                m = _VKN_NUM_RE.search(re.sub(r"[\s.]", "", t))
                if m:
                    return m.group(1)
    return None


def _vkn_from_mersis(c: str):
    """Şirket MERSİS no = 0 + VKN(10) + 5 hane."""
    m = re.search(r"MERS[I1]S\W*N[O0]\W*0(\d{10})\d{5}(?!\d)", c.replace("-", ""))
    return m.group(1) if m else None


def _amount_only(ln: Line) -> bool:
    """Satırda yazı yok, sadece tutar/oran var mı ('*0.45')."""
    return all(parse_amount(b.text) is not None or _is_rate_box(b.text)
               or not re.search(r"[A-Za-z]{2,}", b.text) for b in ln.boxes)


def _labeled_amount(lines, pred):
    """Etiketi pred'i sağlayan ilk satırın en sağdaki tutarı.

    Kıvrık/eğik fişte tutar bir alt ya da üst satıra düşebilir: etiketin satırında
    tutar yoksa, dikeyde en yakın ve sadece tutardan oluşan komşu satıra bakılır.
    """
    for i, ln in enumerate(lines):
        if not pred(compact(ln.text)):
            continue
        am = line_amounts(ln)
        if am:
            return am[-1][1]
        # "TOPKDV 12:49": ayraç ':' okunmuş (sadece etiketli satırda; saatle karışmasın diye genelde değil)
        m = re.search(r"(?<![\d:])(\d{1,6})[:;](\d{2})$", ln.text.strip())
        if m and len(ln.boxes) >= 2:
            return float(f"{m.group(1)}.{m.group(2)}")
        order = (i + 1, i - 1) if _split_direction(lines) == "next" else (i - 1, i + 1)
        for j in order:
            if 0 <= j < len(lines) and _amount_only(lines[j]):
                a = line_amounts(lines[j])
                if a:
                    return a[-1][1]
    return None


def _split_direction(lines) -> str:
    """Etiket ve tutarı ayrı satırlara düşmüş fişte tutarın etiketin altında mı ("next")
    üstünde mi ("prev") olduğu. 'Etiket, tutar, etiket, tutar...' dizileri etiketle
    başlıyorsa altta, tutarla başlıyorsa üsttedir (eğik çekim). Varsayılan: altta."""
    kinds = []
    for ln in lines:
        if _amount_only(ln) and line_amounts(ln):
            kinds.append("A")
        elif re.search(r"[A-Za-z]{3,}", ln.text) and not line_amounts(ln):
            kinds.append("L")
        else:
            kinds.append("-")
    votes = {"next": 0, "prev": 0}
    i = 0
    while i < len(kinds):
        j = i
        while j + 1 < len(kinds) and kinds[j + 1] != kinds[j] and kinds[j + 1] != "-" and kinds[j] != "-":
            j += 1
        if j - i + 1 >= 3:
            votes["next" if kinds[i] == "L" else "prev"] += 1
        i = j + 1
    return "prev" if votes["prev"] > votes["next"] else "next"


_DIGIT2LETTER = str.maketrans("015", "OIS")


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _starts_like(c: str, word: str, maxd: int = 1) -> bool:
    """Satır, OCR hatalarına (1 harf) toleranslı olarak word ile başlıyor mu.
    'TOFLAM', '10PKDV', 'TOPKOV' gibi okumaları yakalar."""
    letters = re.sub(r"[^A-Z]", "", c.translate(_DIGIT2LETTER))
    n = len(word)
    return any(_lev(letters[:k], word) <= maxd for k in (n - 1, n, n + 1) if k <= len(letters))


def _make_rule(d: dict):
    """Config etiket kuralı -> c (boşluksuz, normalize satır) üzerinde çalışan koşul."""
    pos = []
    if "regex" in d:
        rx = re.compile(d["regex"])
        pos.append(lambda c: bool(rx.search(c)))
    if "match" in d:
        mx = re.compile(d["match"])
        pos.append(lambda c: bool(mx.match(c)))
    if "icerir" in d:
        pos.append(lambda c: d["icerir"] in c)
    if "yakin" in d:
        pos.append(lambda c: _starts_like(c, d["yakin"]["kelime"], d["yakin"]["mesafe"]))
    ex = re.compile(d["haric"]) if "haric" in d else None
    no_rate = d.get("oran_yok", False)

    def rule(c):
        return any(p(c) for p in pos) and not (ex and ex.search(c)) and not (no_rate and _RATE_RE.search(c))
    return rule


def _is_toplam(c):
    return _RULES["toplam"](c)


def _is_topkdv(c):
    return _RULES["topkdv"](c)


# Öncelik sırasıyla: ilk eşleşen etiketin tutarı alınır (kurallar config'te)
TOPLAM_LABELS: list = []
TOPKDV_LABELS: list = []


def _is_payment(c):
    """Kartla ödeme satırı ('KREDİ KARTI', 'Krdi Kart Ent', 'BANKA KARTI', 'ORTAK POS'); ödenen tutar = toplam.
    Kart puanı/bakiye satırları hariç ('KAZANILAN BANKKART LIRA: 0,75')."""
    return _RULES["odeme"](c)


def _first_labeled(lines, preds):
    for pred in preds:
        v = _labeled_amount(lines, pred)
        if v is not None:
            return v
    return None


def _find_kdv_table(lines: list[Line]) -> list[KdvRow]:
    hdr_idx, kdv_x, tot_x = None, None, None
    for i, ln in enumerate(lines):
        c = compact(ln.text)
        if _KDV_BASLIK.search(c):
            hdr_idx = i
            for b in ln.boxes:
                bc = compact(b.text)
                if _KDV_TUTAR_SUTUNU in bc:
                    kdv_x = b.cx
                elif _KDV_TOPLAM_SUTUNU in bc:
                    tot_x = b.cx
            break

    rows = []
    if hdr_idx is not None:
        for ln in lines[hdr_idx + 1: hdr_idx + 9]:
            c = compact(ln.text)
            if _KDV_BITIS.search(c):
                break
            am = line_amounts(ln)
            if not am:
                if rows:
                    break
                continue
            rate = line_rate(ln)
            if len(am) >= 2:
                kdv, tot = _kdv_total(am)
            elif kdv_x is not None and tot_x is not None:
                kdv, tot = (am[0], None) if abs(am[0][0] - kdv_x) < abs(am[0][0] - tot_x) else (None, am[0])
            else:
                kdv, tot = None, am[0]
            rows.append(KdvRow(rate, kdv[1] if kdv else None, tot[1] if tot else None,
                               tot[2] if tot else None))
    else:
        # Başlık okunamadıysa: "%oran kdv toplam" biçimli satırlar
        for ln in lines:
            rate = line_rate(ln)
            am = line_amounts(ln)
            if rate is not None and len(am) >= 2 and _is_rate_box(ln.boxes[0].text):
                kdv, tot = _kdv_total(am)
                rows.append(KdvRow(rate, kdv[1], tot[1], tot[2]))
    return rows


def _kdv_total(am):
    """Satırdaki tutarlardan (KDV, KDV dahil toplam).

    Sütun sırası fişten fişe değişir ('KDV | KDV'li toplam' ya da 'Dahil tutar | KDV',
    bazen 'Matrah | KDV | Toplam'). KDV her zaman KDV dahil toplamdan küçüktür.
    """
    last = am[-3:] if len(am) >= 3 else am[-2:]
    return min(last, key=lambda a: a[1]), max(last, key=lambda a: a[1])


def _find_odeme(c: str):
    if _CARD_RE.search(c):
        return "KART"
    if "NAKIT" in c:
        return "NAKİT"
    return None


_CARD_RE = re.compile(r"(?:\d{4,6}[*X#×]{2,}|[*X#×]{4,})(\d{4})(?!\d)")  # maske: * X # × ('97926700x×#5489')

def _find_card(lines: list[Line]):
    """(kart son 4 hane, banka adı). Kart yoksa (None, None)."""
    idx, last4 = None, None
    for i, ln in enumerate(lines):
        m = _CARD_RE.search(compact(ln.text))
        if m:
            idx, last4 = i, m.group(1)
            break
    if idx is None:
        return None, None
    near = compact(" ".join(ln.text for ln in lines[max(0, idx - 4): idx + 5]))
    for pat, name in BANKS + CARD_PROGRAMS:
        if re.search(pat, near):
            return last4, name
    full = compact(" ".join(ln.text for ln in lines))
    for pat, name in BANKS:
        if re.search(pat, full):
            return last4, name
    return last4, None


# ---------------------------------------------------------------- kontrol

def _calc_kdv(total, rate):
    return round(total * rate / (100 + rate), 2)


def _infer_rate(row: KdvRow):
    if row.total is None or row.kdv is None:
        return None
    return min(RATES, key=lambda r: abs(_calc_kdv(row.total, r) - row.kdv))


def _solve_rates(rows: list[KdvRow], topkdv: float, free: list[bool]):
    """TOPKDV'yi tutturan oran kombinasyonunu arar (okunan KDV'ye en yakın olan).

    free[i] False ise o satırın oranı sabit kalır. Tek en iyi çözüm yoksa None.
    """
    choices = [RATES if f else (row.rate,) for row, f in zip(rows, free)]
    best, best_score, tie = None, None, False
    for combo in itertools.product(*choices):
        calc = [_calc_kdv(row.total, rt) for row, rt in zip(rows, combo)]
        if abs(sum(calc) - topkdv) > TOL:
            continue
        score = sum(abs(c - row.kdv) for c, row in zip(calc, rows) if row.kdv is not None)
        if best_score is None or score < best_score - 1e-9:
            best, best_score, tie = combo, score, False
        elif abs(score - best_score) <= 1e-9:
            tie = True
    return None if tie else best


def _fix_totals(rows: list[KdvRow], toplam: float) -> bool:
    """Σ KDV'li toplam ≠ TOPLAM ise alternatif okumaları dener (tek çözüm varsa uygular)."""
    alt_idx = [i for i, row in enumerate(rows) if row.total_alt is not None]
    solutions = []
    for k in range(1, len(alt_idx) + 1):
        for subset in itertools.combinations(alt_idx, k):
            vals = [row.total_alt if i in subset else row.total for i, row in enumerate(rows)]
            if abs(sum(vals) - toplam) <= TOL:
                solutions.append(vals)
        if solutions:
            break
    if len(solutions) != 1:
        return False
    for row, v in zip(rows, solutions[0]):
        row.total = v
    return True


def _totals_ok(rows, toplam):
    tots = [row.total for row in rows]
    return all(v is not None for v in tots) and abs(sum(tots) - toplam) <= TOL


def _item_rate_totals(lines: list[Line]) -> dict:
    """Ürün satırlarından oran bazında KDV dahil toplamlar ('KEK 50G %1 *8,50').

    TOPKDV/TOPLAM satırından önceki, oranı olan satırlar toplanır. Tutar bir alt
    satıra düşmüşse (sadece tutardan oluşan satır) o alınır.
    """
    end = len(lines)
    for i, ln in enumerate(lines):
        c = compact(ln.text)
        if _is_topkdv(c) or _is_toplam(c) or _URUN_TABLO_SONU.search(c):
            end = i
            break
    # e-Arşiv tablosu: "ÜRÜN ADI | MİKTAR | BRM | KDV | FİYAT | TUTAR" -> oran % işaretsiz sütunda
    table = any(all(x.search(compact(ln.text)) for x in _EARSIV_SUTUNU) for ln in lines[:end])
    totals = {}
    for i in range(end):
        ln = lines[i]
        c = compact(ln.text)
        if _URUN_ATLA.search(c):
            continue
        rate = line_rate(ln)
        am = line_amounts(ln)
        if rate is None and table:
            rate = _table_rate(ln.text)
        if rate is None:
            # "1ADX16.50 %01 8696368944173" (adet x fiyat, oran, barkod); tutar alt satırda
            m = _QTY_RATE_RE.search(norm(ln.text))
            if m and i + 1 < end:
                rate, am = int(m.group(1)), line_amounts(lines[i + 1])
        if rate is None:
            continue
        if not am and i + 1 < end and _amount_only(lines[i + 1]):
            am = line_amounts(lines[i + 1])
        if am:
            totals[rate] = totals.get(rate, 0.0) + am[-1][1]
    return {rt: round(v, 2) for rt, v in totals.items()}


_QTY_RATE_RE = None  # configure() ile yüklenir


def _table_rate(text: str):
    """e-Arşiv satırında tutarlardan hemen önceki tek başına oran ('... 1ADET 1 17.50 17.50')."""
    tokens = text.split()
    for k in range(len(tokens) - 2, 0, -1):
        rest = tokens[k + 1:]
        if tokens[k] in _TABLO_ORANLARI and rest and all(re.search(r"\d", t) for t in rest) \
                and parse_amount(rest[-1]) is not None:
            return int(tokens[k])
    return None


def validate(r: Receipt, items: dict | None = None):
    """Fişin kendi rakamlarıyla çapraz kontrol. Gerekirse KDV'yi oran üzerinden yeniden hesaplar."""
    rows = r.kdv_rows
    # KDV tablosu yok ve bir ürün satırı okunamadı: eksik tutarı sırayla her orana ekle;
    # TOPKDV'yi tutturan tek oran varsa kabul et (iki denklem: toplam ve KDV)
    if not rows and items and r.toplam is not None and r.topkdv is not None \
            and not any(abs(_calc_kdv(r.toplam, rt) - r.topkdv) <= TOL for rt in RATES):  # tek oran tutuyorsa gerek yok
        diff = round(r.toplam - sum(items.values()), 2)
        if diff > _TH["urun_fark"]:
            fits = [rt for rt in items
                    if abs(sum(_calc_kdv(t + (diff if k == rt else 0), k) for k, t in items.items()) - r.topkdv) <= TOL]
            if len(fits) == 1:
                items = {k: round(t + (diff if k == fits[0] else 0), 2) for k, t in items.items()}
                r.notlar.append(f"Bir ürün satırı okunamadı; eksik {diff:.2f} TL %{fits[0]} oranına eklenerek "
                                f"düzeltildi (TOPKDV ile doğrulandı)")
    # KDV tablosu yok: ürün satırlarının oran bazında toplamı TOPLAM'ı tutuyorsa dağılımı oradan çıkar
    if not rows and items and r.toplam is not None and abs(sum(items.values()) - r.toplam) <= _TH["urun_fark"]:
        calc_rows = [KdvRow(rt, _calc_kdv(t, rt), t) for rt, t in sorted(items.items())]
        calc_kdv = round(sum(x.kdv for x in calc_rows), 2)
        if r.topkdv is None:
            r.topkdv = calc_kdv
            r.kdv_rows = rows = calc_rows
            r.notlar.append("TOPKDV ürün satırlarından hesaplandı")
        elif abs(calc_kdv - r.topkdv) <= _TH["satir_basina_tol"] * len(calc_rows):
            r.kdv_rows = rows = calc_rows
            r.notlar.append("KDV dağılımı ürün satırlarından çıkarıldı")
    if len(rows) == 1 and rows[0].total is None and r.toplam is not None:
        rows[0].total = r.toplam  # "KDV %10 5,00" gibi tek oranlı satır: KDV dahil toplam = TOPLAM
    # TOPLAM okunamadıysa: KDV tablosu kendi içinde tutarlıysa toplamı oradan al
    if r.toplam is None and rows and all(row.total is not None and row.kdv is not None for row in rows) and all(
            any(abs(_calc_kdv(row.total, rt) - row.kdv) <= _TH["kdv_oran_tol"] for rt in ([row.rate] if row.rate is not None else RATES))
            for row in rows):
        r.toplam = round(sum(row.total for row in rows), 2)
        r.notlar.append("TOPLAM KDV tablosundan hesaplandı")
    if rows and r.toplam is not None and not _totals_ok(rows, r.toplam) \
            and all(row.total is not None for row in rows) and _fix_totals(rows, r.toplam):
        r.notlar.append("KDV'li toplam düzeltildi ('*' rakam okunmuştu)")

    read_rate = [row.rate is not None for row in rows]
    for row in rows:
        if row.rate is None:
            row.rate = _infer_rate(row)

    # TOPKDV okunamadıysa: tablo kendi içinde tutarlıysa oradan al
    if r.topkdv is None and rows and r.toplam is not None and _totals_ok(rows, r.toplam) and all(
            row.rate is not None and row.kdv is not None
            and abs(_calc_kdv(row.total, row.rate) - row.kdv) <= _TH["kdv_oran_tol"] for row in rows):
        r.topkdv = round(sum(row.kdv for row in rows), 2)
        r.notlar.append("TOPKDV KDV tablosundan hesaplandı")

    problems = []
    if r.toplam is None:
        problems.append("TOPLAM bulunamadı")
    if r.topkdv is None:
        problems.append("TOPKDV bulunamadı")

    if rows and r.topkdv is not None:
        read = [row.kdv for row in rows]
        read_ok = all(v is not None for v in read) and abs(sum(read) - r.topkdv) <= TOL
        if not read_ok and len(rows) <= 4 and all(row.total is not None for row in rows):
            # Önce okunan oranları sabit tut, olmazsa hepsini serbest bırak
            combo = _solve_rates(rows, r.topkdv, [not x for x in read_rate])
            if combo is None:
                combo = _solve_rates(rows, r.topkdv, [True] * len(rows))
            if combo is not None:
                for row, rt in zip(rows, combo):
                    row.rate = rt
                    row.kdv = _calc_kdv(row.total, rt)
                r.notlar.append("KDV tutarları oran×toplamdan hesaplandı (okunan tutarsızdı)")
                read_ok = True
        if not read_ok:
            problems.append("Σ KDV ≠ TOPKDV")
    for row, was_read in zip(rows, read_rate):
        if not was_read and row.rate is not None:
            r.notlar.append(f"%{row.rate} oranı tutarlardan çıkarıldı")

    if rows and r.toplam is not None and not _totals_ok(rows, r.toplam):
        problems.append("Σ KDV'li toplam ≠ TOPLAM")

    for row in rows:
        if row.rate is not None and row.total is not None and row.kdv is not None:
            if abs(_calc_kdv(row.total, row.rate) - row.kdv) > _TH["kdv_oran_tol"]:
                problems.append(f"%{row.rate} satırı oranla uyuşmuyor")

    if not rows and r.toplam is not None and r.topkdv is not None:
        # Tablo yok: TOPKDV tek bir oranla tutuyorsa oran bazında satır oluştur
        single = [rt for rt in RATES if abs(_calc_kdv(r.toplam, rt) - r.topkdv) <= TOL]
        if len(single) == 1:
            r.kdv_rows = [KdvRow(single[0], r.topkdv, r.toplam)]
            r.notlar.append(f"KDV tablosu yok; tek oran (%{single[0]}) TOPKDV/TOPLAM'dan bulundu")
        else:
            r.notlar.append("KDV tablosu yok; matrah = TOPLAM − TOPKDV (oran dağılımı bilinmiyor)")
            problems.append("Çapraz kontrol yapılamadı: TOPKDV/TOPLAM doğrulanamadı")

    if r.toplam is None and r.topkdv is None:
        r.kontrol = "EKSİK"
    elif problems:
        r.kontrol = "KONTROL ET"
    elif any(k in n for n in r.notlar for k in ("hesaplandı", "düzeltildi", "alındı")):
        r.kontrol = "DÜZELTİLDİ"
    else:
        r.kontrol = "OK"
    r.notlar.extend(problems)


def parse(lines: list[Line]) -> Receipt:
    full = "\n".join(ln.text for ln in lines)
    c = "|".join(compact(ln.text) for ln in lines)  # ayraç: 'FİŞ NO: 0068' alt satırdaki barkoda yapışmasın
    r = Receipt(raw_lines=[ln.text for ln in lines])
    r.vkn = _find_vkn(c, lines)
    if r.vkn is None:
        r.vkn = _vkn_from_mersis(c)
        if r.vkn:
            r.notlar.append("VKN MERSİS no'dan türetildi")
    r.firma = VKN_MAP.get(r.vkn) or _find_firma(lines, full)
    if r.vkn is None and r.firma:
        r.vkn = next((v for v, name in VKN_MAP.items() if name == r.firma), None)
        if r.vkn:
            r.notlar.append("VKN firma listesinden eklendi")
    r.tarih = _find_date(c)
    r.saat = _find_time(c)
    r.fis_no = _find_fis_no(c)
    r.topkdv = _first_labeled(lines, TOPKDV_LABELS)
    r.toplam = _first_labeled(lines, TOPLAM_LABELS)
    r.kdv_rows = _find_kdv_table(lines)
    if r.toplam is None and not r.kdv_rows:
        # Nakit satırı alınmaz: verilen para ≠ toplam (para üstü)
        pay = _labeled_amount(lines, _is_payment)
        if pay is not None:
            r.toplam = pay
            r.notlar.append("TOPLAM ödeme satırından alındı")
    r.odeme = _find_odeme(c)
    r.kart_son4, r.banka = _find_card(lines)

    slip = r.topkdv is None and not r.kdv_rows and _SLIP_RE.search(c)
    if slip:
        r.toplam = _slip_amount(lines) or r.toplam
    validate(r, _item_rate_totals(lines))
    if slip:
        r.kontrol = "SLİP"
        r.notlar = ["POS slibi: KDV bilgisi yok, vergi belgesi yerine geçmez"]
    return r


_SLIP_RE = None  # configure() ile yüklenir


def _slip_amount(lines):
    """Slipteki işlem tutarı: 'TUTAR' / 'SATIŞ' etiketinin satırı ya da altındaki 2 satır."""
    for i, ln in enumerate(lines):
        c = compact(ln.text)
        if _SLIP_TUTAR.search(c) and not _SLIP_TUTAR_HARIC.search(c):
            for j in (i, i + 1, i + 2):
                if j < len(lines):
                    a = line_amounts(lines[j])
                    if a:
                        return a[-1][1]
    return None


def configure(cfg=None):
    """Belge config'ini yükler (None: varsayılan configs/vergi-fisi.yaml; yol ya da sözlük de verilebilir)."""
    global RATES, TOL, KNOWN_BRANDS, BANKS, CARD_PROGRAMS, _TH, _RULES, TOPLAM_LABELS, TOPKDV_LABELS
    global _NOT_FIRMA, _KDV_BASLIK, _KDV_BITIS, _URUN_TABLO_SONU, _URUN_ATLA, _SLIP_RE, _SLIP_TUTAR
    global _SLIP_TUTAR_HARIC, _KDV_TUTAR_SUTUNU, _KDV_TOPLAM_SUTUNU, _EARSIV_SUTUNU, _TABLO_ORANLARI, _QTY_RATE_RE
    if not isinstance(cfg, dict):
        cfg = load_belge_config(cfg)
    RATES = tuple(cfg["oranlar"])
    TOL = cfg["tolerans"]
    _TH = dict(cfg["esikler"])
    KNOWN_BRANDS = [(m["regex"], m["unvan"]) for m in cfg["markalar"]]
    BANKS = [(m["regex"], m["ad"]) for m in cfg["bankalar"]]
    CARD_PROGRAMS = [(m["regex"], m["ad"]) for m in cfg["kart_programlari"]]
    _RULES = {d["ad"]: _make_rule(d) for d in cfg["toplam_etiketleri"] + cfg["topkdv_etiketleri"] if "ad" in d}
    _RULES["odeme"] = _make_rule(cfg["odeme_satiri"])
    TOPLAM_LABELS = [_make_rule(d) for d in cfg["toplam_etiketleri"]]
    TOPKDV_LABELS = [_make_rule(d) for d in cfg["topkdv_etiketleri"]]
    _NOT_FIRMA = re.compile(cfg["firma_haric"])
    kt, us, sl = cfg["kdv_tablosu"], cfg["urun_satirlari"], cfg["slip"]
    _KDV_BASLIK, _KDV_BITIS = re.compile(kt["baslik"]), re.compile(kt["bitis"])
    _KDV_TUTAR_SUTUNU, _KDV_TOPLAM_SUTUNU = kt["tutar_sutunu"], kt["toplam_sutunu"]
    _URUN_TABLO_SONU, _URUN_ATLA = re.compile(us["tablo_sonu"]), re.compile(us["atla"])
    _EARSIV_SUTUNU = [re.compile(x) for x in us["e_arsiv_sutunu"]]
    _TABLO_ORANLARI = tuple(us["tablo_oranlari"])
    _QTY_RATE_RE = re.compile(r"X\s*\d+[.,]\d{2}\s*\S?(" + us["adet_oran"] + r")\s+\d{7,13}")
    _SLIP_RE = re.compile(sl["isaretler"])
    _SLIP_TUTAR, _SLIP_TUTAR_HARIC = re.compile(sl["tutar"]), re.compile(sl["tutar_haric"])


configure()
