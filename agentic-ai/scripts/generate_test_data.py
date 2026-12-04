#!/usr/bin/env python3
"""Generate test SAP Excel records and test invoices (English and Urdu, two of each).

Run from the agentic-ai folder:
    PYTHONPATH=src python scripts/generate_test_data.py --verify

Excel: adds test vendors, bank accounts, POs, service lines, entry sheets and release codes to the
exports in data/sap_excel. The column names come from integrations/sap_reader.py, so the files and
the reader stay in step. A row whose key already exists is left unchanged. The first time a file is
changed it is copied to <name>.xlsx.bak.

Invoices: writes TEST-EN-001, TEST-EN-002, TEST-UR-001 and TEST-UR-002 as PDFs to data/test_invoices.
Each language has one invoice with a PO and one without. The PO-less invoices are identified by tax ID.
Urdu needs a font with Arabic-script glyphs. Pass --font, or set URDU_FONT. On Windows, Tahoma or Arial
work. Requires: pip install arabic-reshaper python-bidi
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import arabic_reshaper
import pandas as pd
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from integrations.sap_reader import (
    COLUMNS,
    FILES,
    PROJECT_ROOT,
    ExcelTables,
    SAPReader,
    pad,
)

D = Decimal
COMPANY_CODE = "1000"
CREATOR = "1001"
SES_ACCEPTED_DEFAULT = "A"
BILL_TO = {"en": "TEST COMPANY LTD", "ur": "ٹیسٹ کمپنی لمیٹڈ"}


@dataclass(frozen=True)
class Vendor:
    id: str
    name_en: str
    name_ur: str
    country: str
    city_en: str
    city_ur: str
    tax_id: str
    tax_label_en: str
    tax_label_ur: str
    bank_country: str
    bank_key: str
    account: str
    iban: str

    @property
    def sap_name(self) -> str:
        """The name held in LFA1: Urdu for Pakistani vendors, English otherwise."""
        return self.name_ur if self.country == "PK" else self.name_en


VENDOR_SA_1 = Vendor(
    id="0000100001",
    name_en="TEST HANDLING SERVICES LLC",
    name_ur="ٹیسٹ ہینڈلنگ سروسز ایل ایل سی",
    country="SA",
    city_en="Riyadh, Saudi Arabia",
    city_ur="ریاض، سعودی عرب",
    tax_id="300000000000003",
    tax_label_en="VAT Registration No",
    tax_label_ur="ٹیکس رجسٹریشن نمبر",
    bank_country="SA",
    bank_key="80",
    account="000000608010167519",
    iban="SA0380000000608010167519",
)
VENDOR_SA_2 = Vendor(
    id="0000100002",
    name_en="DESERT CARGO SERVICES LLC",
    name_ur="ڈیزرٹ کارگو سروسز ایل ایل سی",
    country="SA",
    city_en="Jeddah, Saudi Arabia",
    city_ur="جدہ، سعودی عرب",
    tax_id="300000000000102",
    tax_label_en="VAT Registration No",
    tax_label_ur="ٹیکس رجسٹریشن نمبر",
    bank_country="SA",
    bank_key="10",
    account="000000123456789012",
    iban="SA0310000000123456789012",
)
VENDOR_PK_1 = Vendor(
    id="0000100003",
    name_en="LAHORE LOGISTICS SERVICES (PVT) LTD",
    name_ur="لاہور لاجسٹکس سروسز (پرائیویٹ) لمیٹڈ",
    country="PK",
    city_en="Lahore, Pakistan",
    city_ur="لاہور، پاکستان",
    tax_id="1234567890123",
    tax_label_en="STRN",
    tax_label_ur="ایس ٹی آر این",
    bank_country="PK",
    bank_key="SCBL",
    account="1123456702",
    iban="PK36SCBL0000001123456702",
)
VENDOR_PK_2 = Vendor(
    id="0000100004",
    name_en="KARACHI FACILITIES MANAGEMENT",
    name_ur="کراچی فیسلٹی مینجمنٹ",
    country="PK",
    city_en="Karachi, Pakistan",
    city_ur="کراچی، پاکستان",
    tax_id="9876543210987",
    tax_label_en="STRN",
    tax_label_ur="ایس ٹی آر این",
    bank_country="PK",
    bank_key="MUCB",
    account="0000002233445566",
    iban="PK70MUCB0000002233445566",
)
VENDORS = [VENDOR_SA_1, VENDOR_SA_2, VENDOR_PK_1, VENDOR_PK_2]


@dataclass(frozen=True)
class PurchaseOrder:
    po: str
    vendor: Vendor
    currency: str
    release_group: str
    strategy: str
    release_status: str  # FRGZU
    release_indicator: str  # FRGKE
    release_pending: str  # FRGRL
    package: str
    lines: tuple[tuple[str, str, Decimal], ...]  # (line number, text, net value)
    ses_number: str
    ses_accepted: bool

    @property
    def net(self) -> Decimal:
        return sum((amount for _, _, amount in self.lines), D("0"))


POS = [
    PurchaseOrder(
        po="4500001234",
        vendor=VENDOR_SA_1,
        currency="SAR",
        release_group="R1",
        strategy="S1",
        release_status="XX",
        release_indicator="2",
        release_pending="",
        package="0000000101",
        lines=(
            ("0000000001", "Ground handling service - passenger", D("600.00")),
            ("0000000002", "Ground handling service - cargo", D("400.00")),
        ),
        ses_number="0100000001",
        ses_accepted=True,
    ),
    PurchaseOrder(
        po="4500001236",
        vendor=VENDOR_PK_1,
        currency="PKR",
        release_group="R1",
        strategy="S2",
        release_status="X",
        release_indicator="1",
        release_pending="X",
        package="0000000102",
        lines=(
            ("0000000001", "زمینی سامان کی ترسیل", D("50000.00")),
            ("0000000002", "دیکھ بھال کی خدمت", D("35000.00")),
        ),
        ses_number="0100000002",
        ses_accepted=False,
    ),
]

RELEASE_STRATEGIES = {("R1", "S1"): ["A1", "A2"], ("R1", "S2"): ["A1", "A2", "A3"]}
RELEASE_CODES = {
    ("R1", "A1"): ("1", "Department manager"),
    ("R1", "A2"): ("1", "Finance manager"),
    ("R1", "A3"): ("1", "Procurement head"),
}
RELEASE_USERS = {
    ("R1", "A1"): ["2001"],
    ("R1", "A2"): ["2002", "2003"],
    ("R1", "A3"): ["2004"],
}


@dataclass(frozen=True)
class Invoice:
    number: str
    lang: str  # "en" or "ur"
    date: str
    vendor: Vendor
    po: str  # "" for an invoice without a PO
    currency: str
    vat_rate: Decimal
    lines: tuple[tuple[str, Decimal], ...]

    @property
    def net(self) -> Decimal:
        return sum((amount for _, amount in self.lines), D("0"))

    @property
    def vat(self) -> Decimal:
        return (self.net * self.vat_rate).quantize(D("0.01"), ROUND_HALF_UP)

    @property
    def total(self) -> Decimal:
        return self.net + self.vat


INVOICES = [
    Invoice(
        "TEST-EN-001",
        "en",
        "2026-12-01",
        VENDOR_SA_1,
        "4500001234",
        "SAR",
        D("0.15"),
        (
            ("Ground handling service - passenger", D("600.00")),
            ("Ground handling service - cargo", D("400.00")),
        ),
    ),
    Invoice(
        "TEST-EN-002",
        "en",
        "2026-12-02",
        VENDOR_SA_2,
        "",
        "SAR",
        D("0.15"),
        (("Cargo warehousing - monthly", D("2000.00")),),
    ),
    Invoice(
        "TEST-UR-001",
        "ur",
        "2026-12-01",
        VENDOR_PK_1,
        "4500001236",
        "PKR",
        D("0.18"),
        (("زمینی سامان کی ترسیل", D("50000.00")), ("دیکھ بھال کی خدمت", D("35000.00"))),
    ),
    Invoice(
        "TEST-UR-002",
        "ur",
        "2026-12-03",
        VENDOR_PK_2,
        "",
        "PKR",
        D("0.18"),
        (("فیسلٹی مینجمنٹ سروس", D("40000.00")),),
    ),
]


# ---------------------------------------------------------------------------
# Excel records
# ---------------------------------------------------------------------------


def build_records(ses_accepted: str) -> dict[str, list[dict[str, str]]]:
    """Logical records per table (field names as in sap_reader.COLUMNS)."""
    rec: dict[str, list[dict[str, str]]] = defaultdict(list)

    for v in VENDORS:
        rec["vendor"].append(
            {
                "vendor_id": v.id,
                "name": v.sap_name,
                "country": v.country,
                "tax_id_1": v.tax_id,
                "tax_id_2": "",
            }
        )
        rec["bank"].append(
            {
                "vendor_id": v.id,
                "bank_country": v.bank_country,
                "bank_key": v.bank_key,
                "account": v.account,
            }
        )
        rec["iban"].append(
            {
                "bank_country": v.bank_country,
                "bank_key": v.bank_key,
                "account": v.account,
                "iban": v.iban,
            }
        )

    for po in POS:
        rec["po_header"].append(
            {
                "po": po.po,
                "vendor_id": po.vendor.id,
                "company_code": COMPANY_CODE,
                "currency": po.currency,
                "deleted": "",
                "document_type": "NB",
                "document_date": "2026-11-25",
                "status": "",
            }
        )
        rec["po_release"].append(
            {
                "po": po.po,
                "creator": CREATOR,
                "release_group": po.release_group,
                "release_strategy": po.strategy,
                "release_indicator": po.release_indicator,
                "release_status": po.release_status,
                "release_pending": po.release_pending,
                "deleted": "",
            }
        )
        rec["po_items"].append(
            {
                "po": po.po,
                "item": "00010",
                "package": po.package,
                "deleted": "",
                "short_text": "Services",
                "net_value": str(po.net),
            }
        )
        for line, text, net in po.lines:
            rec["service_lines"].append(
                {
                    "package": po.package,
                    "line": line,
                    "service_number": "",
                    "text": text,
                    "quantity": "1",
                    "unit": "EA",
                    "gross_price": str(net),
                    "net_value": str(net),
                    "tax_code": "",
                    "deleted": "",
                }
            )
        rec["service_accounts"].append(
            {
                "package": po.package,
                "gl": "0000400100",
                "cost_center": "1000100",
            }
        )
        rec["ses"].append(
            {
                "number": po.ses_number,
                "po": po.po,
                "currency": po.currency,
                "approval": ses_accepted if po.ses_accepted else "",
                "deleted": "",
            }
        )

    for (group, strategy), codes in RELEASE_STRATEGIES.items():
        slots = codes + [""] * (8 - len(codes))
        rec["release_strategy"].append(
            {
                "release_group": group,
                "strategy": strategy,
                **{f"code_{i}": slot for i, slot in enumerate(slots, start=1)},
            }
        )
    for (group, code), (role, description) in RELEASE_CODES.items():
        rec["release_code"].append(
            {
                "release_group": group,
                "code": code,
                "workflow_role": role,
                "description": description,
            }
        )
    for (group, code), users in RELEASE_USERS.items():
        for user in users:
            rec["release_users"].append(
                {
                    "release_group": group,
                    "code": code,
                    "plant": "",
                    "user": user,
                }
            )
    return rec


# The key that identifies a row in each table, as logical field names.
KEY_FIELDS = {
    "vendor": ("vendor_id",),
    "bank": ("vendor_id", "bank_key", "account"),
    "iban": ("bank_country", "bank_key", "account"),
    "po_header": ("po",),
    "po_release": ("po",),
    "po_items": ("po", "item"),
    "service_lines": ("package", "line"),
    "service_accounts": ("package", "gl", "cost_center"),
    "ses": ("number",),
    "release_strategy": ("release_group", "strategy"),
    "release_code": ("release_group", "code"),
    "release_users": ("release_group", "code", "plant", "user"),
}


def key_of(table: str, record: dict[str, str]) -> tuple[str, ...]:
    return tuple(
        pad(table, field, record.get(field, "")) for field in KEY_FIELDS[table]
    )


def write_excel(sap_dir: Path, records: dict[str, list[dict[str, str]]]) -> None:
    sap_dir.mkdir(parents=True, exist_ok=True)

    tables_by_file: dict[str, list[str]] = defaultdict(list)
    for table in KEY_FIELDS:
        tables_by_file[FILES[table]].append(table)

    for file_name, tables in tables_by_file.items():
        path = sap_dir / file_name
        existing = (
            pd.read_excel(path, dtype=str, keep_default_na=False).map(
                lambda v: v.strip() if isinstance(v, str) else v
            )
            if path.exists()
            else pd.DataFrame()
        )

        existing_keys: dict[str, set[tuple[str, ...]]] = {t: set() for t in tables}
        for _, row in existing.iterrows():
            for t in tables:
                logical = {
                    f: str(row.get(h, "")).strip() for f, h in COLUMNS[t].items()
                }
                existing_keys[t].add(key_of(t, logical))

        # One output row per key. Both EKKO tables (header and release) land in the same row.
        merged: dict[tuple[str, ...], dict[str, str]] = {}
        added = {t: 0 for t in tables}
        present = {t: 0 for t in tables}
        for t in tables:
            for record in records.get(t, []):
                key = key_of(t, record)
                if key in existing_keys[t]:
                    present[t] += 1
                    continue
                added[t] += 1
                merged.setdefault(key, {}).update(
                    {
                        COLUMNS[t][field]: str(value)
                        for field, value in record.items()
                        if field in COLUMNS[t]
                    }
                )

        if not merged and path.exists():
            print(f"{file_name}: nothing to add")
            continue

        expected_headers = list(
            dict.fromkeys(h for t in tables for h in COLUMNS[t].values())
        )
        existing_headers = list(existing.columns)
        headers = existing_headers + [
            h for h in expected_headers if h not in existing_headers
        ]
        new_rows = pd.DataFrame(list(merged.values()))
        out = (
            pd.concat([existing, new_rows], ignore_index=True)
            .reindex(columns=headers)
            .fillna("")
        )

        if path.exists():
            backup = path.with_name(path.name + ".bak")
            if not backup.exists():
                shutil.copy2(path, backup)
        out.to_excel(path, index=False, engine="openpyxl")

        summary = ", ".join(f"{t} +{added[t]} (already {present[t]})" for t in tables)
        print(f"{file_name}: {summary}")


# ---------------------------------------------------------------------------
# Invoice PDFs
# ---------------------------------------------------------------------------

ARABIC = re.compile(r"[\u0600-\u06FF]")
URDU_FONT_NAME = "UrduFont"
LABELS = {
    "en": {
        "title": "TAX INVOICE",
        "number": "Invoice No",
        "date": "Invoice Date",
        "terms": "Payment Terms: Net 30",
        "supplier": "Supplier",
        "bill_to": "Bill To",
        "company": "Company Code",
        "po": "PO Number",
        "no_po": "Not applicable",
        "currency": "Currency",
        "bank": "Bank",
        "bank_name": "Test Bank",
        "iban": "IBAN",
        "item": "Item",
        "qty": "Qty",
        "price": "Unit Price",
        "total": "Total",
        "net": "Net Amount",
        "vat": "VAT",
        "grand": "Total Amount",
    },
    "ur": {
        "title": "ٹیکس انوائس",
        "number": "انوائس نمبر",
        "date": "تاریخ",
        "terms": "ادائیگی کی شرائط: 30 دن",
        "supplier": "سپلائر",
        "bill_to": "خریدار",
        "company": "کمپنی کوڈ",
        "po": "پی او نمبر",
        "no_po": "لاگو نہیں",
        "currency": "کرنسی",
        "bank": "بینک",
        "bank_name": "ٹیسٹ بینک",
        "iban": "آئی بی اے این",
        "item": "تفصیل",
        "qty": "مقدار",
        "price": "قیمت",
        "total": "کل",
        "net": "خالص رقم",
        "vat": "ٹیکس",
        "grand": "کل رقم",
    },
}


def shaped(text: str) -> str:
    """Join Arabic letters and set the right-to-left order. Text without Arabic is unchanged."""
    if not ARABIC.search(text):
        return text
    return get_display(arabic_reshaper.reshape(text))


def find_font(explicit: Path | None) -> Path:
    candidates = [
        explicit,
        Path(os.environ["URDU_FONT"]) if os.environ.get("URDU_FONT") else None,
        Path("/usr/share/fonts/truetype/freefont/FreeSerif.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"),
        Path("C:/Windows/Fonts/tahoma.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ]
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate
    raise SystemExit(
        "No Arabic-script font found for the Urdu invoices. Pass --font PATH "
        "(on Windows, C:/Windows/Fonts/tahoma.ttf works)."
    )


def draw_invoice(inv: Invoice, path: Path) -> None:
    rtl = inv.lang == "ur"
    labels = LABELS[inv.lang]
    face = URDU_FONT_NAME if rtl else "Helvetica"
    bold = "Helvetica-Bold"
    width, height = A4
    left, right = 50, width - 50
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle(inv.number)

    def at(x: float, align: str) -> tuple[float, str]:
        # Urdu pages are mirrored: the start of a line is on the right.
        if not rtl:
            return x, align
        return width - x, {"left": "right", "right": "left", "center": "center"}[align]

    def rule(x1: float, x2: float, y: float) -> None:
        start, _ = at(x1, "left")
        end, _ = at(x2, "right")
        c.line(start, y, end, y)

    def put(
        x: float,
        y: float,
        text: str,
        align: str = "left",
        size: int = 10,
        font: str | None = None,
    ) -> None:
        x, align = at(x, align)
        c.setFont(font or face, size)
        value = shaped(text)
        if align == "left":
            c.drawString(x, y, value)
        elif align == "right":
            c.drawRightString(x, y, value)
        else:
            c.drawCentredString(x, y, value)

    def pair(y: float, label: str, value: str) -> None:
        put(left, y, label)
        put(left + 170, y, value)

    y = height - 60
    put(width / 2, y, labels["title"], "center", 18, bold if not rtl else face)
    y -= 36

    pair(y, labels["number"], inv.number)
    y -= 16
    pair(y, labels["date"], inv.date)
    y -= 16
    put(left, y, labels["terms"])
    y -= 22

    vendor = inv.vendor
    pair(y, labels["supplier"], vendor.name_ur if rtl else vendor.name_en)
    y -= 16
    pair(y, "", vendor.city_ur if rtl else vendor.city_en)
    y -= 16
    pair(y, vendor.tax_label_ur if rtl else vendor.tax_label_en, vendor.tax_id)
    y -= 16
    pair(y, labels["bill_to"], BILL_TO[inv.lang])
    y -= 16
    pair(y, labels["company"], COMPANY_CODE)
    y -= 16
    pair(y, labels["po"], inv.po or labels["no_po"])
    y -= 16
    pair(y, labels["currency"], inv.currency)
    y -= 16
    pair(y, labels["bank"], labels["bank_name"])
    y -= 16
    pair(y, labels["iban"], vendor.iban)
    y -= 30

    # Line items: description, qty, unit price, total.
    rule(left, right, y)
    y -= 14
    put(left, y, labels["item"], font=bold if not rtl else face)
    put(340, y, labels["qty"], "right", font=bold if not rtl else face)
    put(430, y, labels["price"], "right", font=bold if not rtl else face)
    put(right, y, labels["total"], "right", font=bold if not rtl else face)
    y -= 6
    rule(left, right, y)
    y -= 16
    for description, amount in inv.lines:
        put(left, y, description)
        put(340, y, "1", "right")
        put(430, y, f"{amount:,.2f}", "right")
        put(right, y, f"{amount:,.2f}", "right")
        y -= 16
    y -= 8
    rule(330, right, y)
    y -= 16

    tax_name = f"{labels['vat']} {inv.vat_rate * 100:.0f}%"
    for label, value in (
        (labels["net"], inv.net),
        (tax_name, inv.vat),
        (labels["grand"], inv.total),
    ):
        put(330, y, label, font=bold if label == labels["grand"] and not rtl else face)
        put(
            right,
            y,
            f"{value:,.2f} {inv.currency}",
            "right",
            font=bold if label == labels["grand"] and not rtl else face,
        )
        y -= 16

    c.showPage()
    c.save()


# ---------------------------------------------------------------------------
# Verification against the reader
# ---------------------------------------------------------------------------


def verify(sap_dir: Path) -> bool:
    from agents.po_approval import assess_po_approval

    reader = SAPReader(ExcelTables(sap_dir))
    ok = True
    for inv in INVOICES:
        if not inv.po:
            found = reader.find_vendor_by_tax_id(inv.vendor.tax_id)
            good = found == inv.vendor.id
            ok &= good
            print(
                f"{inv.number}: tax ID {inv.vendor.tax_id} -> {found} {'OK' if good else 'FAIL'}"
            )
        banks = {a["iban"] for a in reader.get_vendor_bank_accounts(inv.vendor.id)}
        ok &= inv.vendor.iban in banks
        if inv.po:
            context = reader.get_purchase_order_context(inv.po, inv.vendor.id)
            total = (
                Decimal(context["total_amount"])
                if context and context["total_amount"]
                else None
            )
            good = total == inv.net
            ok &= good
            print(
                f"{inv.number}: PO {inv.po} net {total} vs invoice {inv.net} {'OK' if good else 'FAIL'}"
            )
    for po in POS:
        result = assess_po_approval(reader, po.po)
        print(
            f"PO {po.po}: release state {result.state.value}; {result.reasons or 'no reasons'}"
        )
    print("VERIFY", "PASS" if ok else "FAIL")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--sap-dir", type=Path, default=PROJECT_ROOT / "data" / "sap_excel"
    )
    parser.add_argument(
        "--invoice-dir", type=Path, default=PROJECT_ROOT / "data" / "test_invoices"
    )
    parser.add_argument(
        "--font", type=Path, help="TTF/OTF font with Arabic-script glyphs"
    )
    parser.add_argument(
        "--ses-accepted",
        default=SES_ACCEPTED_DEFAULT,
        help="FRGKE/ESSR approval value that means accepted (match your SAP_ config)",
    )
    parser.add_argument("--only", choices=["all", "sap", "invoices"], default="all")
    parser.add_argument(
        "--verify", action="store_true", help="check the output with the SAP reader"
    )
    args = parser.parse_args()

    if args.only in ("all", "sap"):
        write_excel(args.sap_dir, build_records(args.ses_accepted))

    if args.only in ("all", "invoices"):
        pdfmetrics.registerFont(TTFont(URDU_FONT_NAME, str(find_font(args.font))))
        args.invoice_dir.mkdir(parents=True, exist_ok=True)
        for inv in INVOICES:
            path = args.invoice_dir / f"{inv.number}.pdf"
            draw_invoice(inv, path)
            print(f"wrote {path}")

    if args.verify:
        return 0 if verify(args.sap_dir) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
