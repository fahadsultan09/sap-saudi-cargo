"""Business checks for the SCANNER. Pure functions: plain values in, CheckResult out, no I/O.

Each check returns PASS, WARNING (worth a look), FAIL, NOT_CHECKED (the data or the SAP lookup was
not available) or NOT_APPLICABLE. FAIL and NOT_CHECKED block the invoice for review. WARNING and
NOT_APPLICABLE do not.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

PASS = "PASS"
WARNING = "WARNING"
FAIL = "FAIL"
NOT_CHECKED = "NOT_CHECKED"
NOT_APPLICABLE = "NOT_APPLICABLE"
BLOCKING = frozenset({FAIL, NOT_CHECKED})

DEFAULT_TOLERANCE = Decimal("0.01")
# Largest net amount difference treated as rounding: a warning, in the invoice currency.
ROUNDING_LIMIT = Decimal("1.00")
SAUDI_COUNTRY = "SA"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


def blocking(results: Iterable[CheckResult]) -> list[CheckResult]:
    return [r for r in results if r.status in BLOCKING]


def _dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def normalize_id(value: Any) -> str:
    text = str(value or "").strip()
    return text.zfill(10) if text.isdigit() else text


def normalize_iban(value: Any) -> str:
    return "".join(str(value or "").split()).upper()


def check_arithmetic(
    net: Any,
    tax: Any,
    gross: Any,
    line_totals: Sequence[Any],
    tolerance: Decimal = DEFAULT_TOLERANCE,
    *,
    discount: Any = None,
    freight: Any = None,
) -> list[CheckResult]:
    n, t, g = _dec(net), _dec(tax), _dec(gross)
    lines = [_dec(x) for x in line_totals]
    results: list[CheckResult] = []

    if n is None or not lines or any(x is None for x in lines):
        results.append(CheckResult("net_amount", NOT_CHECKED, "Line totals or net amount missing"))
    else:
        results.append(_check_net(sum(lines, Decimal("0")), n, t, _dec(discount), _dec(freight), tolerance))

    if n is None or t is None or g is None:
        results.append(CheckResult("gross_amount", NOT_CHECKED, "Net, tax or gross amount missing"))
    else:
        ok = abs(n + t - g) <= tolerance
        results.append(CheckResult(
            "gross_amount",
            PASS if ok else FAIL,
            "Net plus VAT equals the gross amount" if ok else "Net plus VAT does not equal the gross amount",
            {"net": str(n), "tax": str(t), "gross": str(g)},
        ))
    return results


def _check_net(
    total: Decimal,
    net: Decimal,
    tax: Decimal | None,
    discount: Decimal | None,
    freight: Decimal | None,
    tolerance: Decimal,
) -> CheckResult:
    """Lines against the net amount. A difference that is rounding, or is explained by tax in the
    line amounts or by discount and freight, is a WARNING; any other difference is a FAIL."""
    details = {"line_sum": str(total), "net": str(net), "difference": str(total - net)}

    def result(status: str, message: str) -> CheckResult:
        return CheckResult("net_amount", status, message, details)

    def close(value: Decimal) -> bool:
        return abs(value - net) <= ROUNDING_LIMIT

    if abs(total - net) <= tolerance:
        return result(PASS, "Lines sum to the net amount")
    if close(total):
        return result(WARNING, f"Lines differ from the net amount by {abs(total - net)}: treated as rounding")
    if tax and close(total - tax):
        return result(WARNING, f"Line amounts include tax: they equal the net amount after removing tax of {tax}")
    # Some invoices print a discount as a negative number.
    less, plus = abs(discount or Decimal("0")), freight or Decimal("0")
    if (less or plus) and close(total - less + plus):
        return result(WARNING, f"Lines equal the net amount after discount {less} and freight {plus}")
    return result(FAIL, "Lines do not sum to the net amount")


def check_zatca(supplier_country: Any) -> CheckResult:
    country = str(supplier_country or "").strip().upper()
    if not country:
        return CheckResult("zatca", NOT_CHECKED, "Supplier country unknown; ZATCA not determined")
    if country != SAUDI_COUNTRY:
        return CheckResult("zatca", NOT_APPLICABLE, f"Foreign supplier ({country}); ZATCA does not apply")
    # Saudi invoices need ZATCA e-invoice validation, which is not implemented yet.
    return CheckResult("zatca", NOT_CHECKED, "Saudi supplier: ZATCA e-invoice validation is not implemented")


def check_vendor(vendor_id: Any, vendor: dict[str, Any] | None) -> CheckResult:
    wanted = normalize_id(vendor_id)
    if not wanted:
        return CheckResult("vendor", NOT_CHECKED, "No vendor number on the invoice")
    if vendor is None:
        return CheckResult("vendor", FAIL, "Vendor not found in SAP", {"vendor_id": wanted})
    if normalize_id(vendor.get("vendor_id")) != wanted:
        return CheckResult("vendor", FAIL, "SAP returned a different vendor", {"vendor_id": wanted})
    name = vendor.get("name") or wanted
    return CheckResult("vendor", PASS, f"Vendor validated against SAP: {name} ({wanted})")


def check_bank(iban: Any, accounts: Sequence[dict[str, Any]] | None) -> CheckResult:
    """accounts is None when the vendor was not looked up; [] when SAP has no bank account for it."""
    wanted = normalize_iban(iban)
    if not wanted:
        return CheckResult("bank", NOT_CHECKED, "No IBAN on the invoice")
    if accounts is None:
        return CheckResult("bank", NOT_CHECKED, "Vendor not looked up; bank details not checked")
    if not accounts:
        return CheckResult("bank", FAIL, "Vendor has no bank account in SAP")
    sap_ibans = {normalize_iban(a.get("iban")) for a in accounts} - {""}
    if not sap_ibans:
        return CheckResult("bank", NOT_CHECKED, "SAP bank records have no IBAN to compare")
    if wanted in sap_ibans:
        return CheckResult("bank", PASS, "Bank details verified against SAP")
    return CheckResult("bank", FAIL, "Invoice IBAN is not among the vendor's bank accounts in SAP")


def check_duplicate(existing: Sequence[dict[str, Any]] | None) -> CheckResult:
    """existing is None when the check could not be run (no invoice number or vendor, or SAP cannot do it)."""
    if existing is None:
        return CheckResult("duplicate", NOT_CHECKED, "Duplicate check could not be run")
    if not existing:
        return CheckResult("duplicate", PASS, "No matching invoice in SAP")
    count = len(existing)
    return CheckResult(
        "duplicate", FAIL,
        f"Invoice already exists in SAP ({count} match{'es' if count != 1 else ''})",
        {"matches": count},
    )