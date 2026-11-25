"""Sonuçları Excel'e yazar. Sütun düzeni sutunlar.json'dan gelir (bkz. config.py)."""
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import load_config

MONEY = "#,##0.00"
FILLS = {
    "OK": PatternFill("solid", fgColor="C6EFCE"),
    "DÜZELTİLDİ": PatternFill("solid", fgColor="DDEBF7"),
    "KONTROL ET": PatternFill("solid", fgColor="FFEB9C"),
    "EKSİK": PatternFill("solid", fgColor="FFC7CE"),
    "SLİP": PatternFill("solid", fgColor="E7E6E6"),
}


def _dosya(res):
    return res.file if res.index == 1 else f"{res.file} ({res.index})"


# alan -> (değer fonksiyonu, tür). tür: money / date / text
FIELDS = {
    "tarih": (lambda res: res.receipt.tarih, "date"),
    "fis_no": (lambda res: res.receipt.fis_no, "text"),
    "firma": (lambda res: res.receipt.firma, "text"),
    "vkn": (lambda res: res.receipt.vkn, "text"),
    "kdvsiz": (lambda res: next((r.total for r in res.receipt.kdv_rows if r.rate == 0), None), "money"),
    "toplam_matrah": (lambda res: res.receipt.toplam_matrah, "money"),
    "topkdv": (lambda res: res.receipt.topkdv, "money"),
    "toplam": (lambda res: res.receipt.toplam, "money"),
    "kart_son4": (lambda res: res.receipt.kart_son4, "text"),
    "banka": (lambda res: res.receipt.banka, "text"),
    "odeme": (lambda res: res.receipt.odeme, "text"),
    "saat": (lambda res: res.receipt.saat, "text"),
    "kontrol": (lambda res: res.receipt.kontrol, "text"),
    "notlar": (lambda res: "; ".join(res.receipt.notlar), "text"),
    "dosya": (_dosya, "text"),
}


def _rate_getter(rate, part):
    def get(res):
        row = next((r for r in res.receipt.kdv_rows if r.rate == rate), None)
        if row is None:
            return None
        return row.matrah if part == "matrah" else row.kdv
    return get


def build_columns(results, cfg):
    """Ayardan [(başlık, alan, değer fonksiyonu, tür)] listesi üretir."""
    seen = {row.rate for res in results for row in res.receipt.kdv_rows if row.rate is not None}
    rates = sorted(set(cfg["kdv_oranlari"]) | (seen - {0}))
    cols = []
    for c in cfg["sutunlar"]:
        if not c.get("goster"):
            continue
        alan = c["alan"]
        if alan == "kdv_oranlari":
            m_tpl, _, k_tpl = c["baslik"].partition("|")
            for r in rates:
                cols.append((m_tpl.strip().format(oran=r), alan, _rate_getter(r, "matrah"), "money"))
                cols.append(((k_tpl or "KDV %{oran}").strip().format(oran=r), alan, _rate_getter(r, "kdv"), "money"))
        elif alan == "kdvsiz":
            if 0 in seen:  # sadece %0'lı kalem varsa
                cols.append((c["baslik"], alan, *FIELDS[alan]))
        elif alan in FIELDS:
            cols.append((c["baslik"], alan, *FIELDS[alan]))
    return cols


def write_excel(results, path, raw=False, cfg=None):
    cfg = cfg or load_config()
    cols = build_columns(results, cfg)

    wb = Workbook()
    ws = wb.active
    ws.title = "Fişler"
    ws.append([h for h, *_ in cols])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True, vertical="center")

    for res in results:
        ws.append([get(res) for _, _, get, _ in cols])
        n = ws.max_row
        for i, (_, alan, _, kind) in enumerate(cols, 1):
            cell = ws.cell(n, i)
            if kind == "date":
                cell.number_format = cfg["tarih_formati"]
            elif kind == "money":
                cell.number_format = MONEY
            if alan == "kontrol":
                if res.receipt.kontrol in FILLS:
                    cell.fill = FILLS[res.receipt.kontrol]
                if res.receipt.notlar:
                    cell.comment = Comment("\n".join(res.receipt.notlar), "Fiş OCR", width=320, height=120)

    money_idx = [i for i, (*_, kind) in enumerate(cols, 1) if kind == "money"]
    last = ws.max_row
    if cfg["toplam_satiri"] and last > 1 and money_idx:
        ws.append([])
        ws.append(["TOPLAM"])
        tr = ws.max_row
        ws.cell(tr, 1).font = Font(bold=True)
        for i in money_idx:
            L = get_column_letter(i)
            c = ws.cell(tr, i, f"=SUM({L}2:{L}{last})")
            c.font = Font(bold=True)
            c.number_format = MONEY

    widths = {"firma": 30, "notlar": 45, "dosya": 28, "tarih": 11, "fis_no": 8, "kart_son4": 9}
    for i, (_, alan, *_) in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(alan, 13)
    ws.freeze_panes = "B2"

    if raw:
        rs = wb.create_sheet("Ham OCR")
        rs.append(["Dosya", "Fiş #", "Satır", "Metin"])
        for c in rs[1]:
            c.font = Font(bold=True)
        for res in results:
            for n, text in enumerate(res.receipt.raw_lines, 1):
                rs.append([res.file, res.index, n, text])
        rs.column_dimensions["A"].width = 28
        rs.column_dimensions["D"].width = 60

    wb.save(path)
