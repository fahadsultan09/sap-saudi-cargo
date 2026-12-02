"""Run the VERIFIER against live SAP OData with hand-typed invoice values (read-only, GET only).

Usage (VPN on, SAP_ODATA_* set in config/.env):
  .venv\\Scripts\\python.exe scripts\\check_verifier_live.py --po 4200001310 --amount 100.00 \\
      --supplier 1100006 --invoice-number INV-TEST-1 --currency SAR --company-code 1000 \\
      --line "Cleaning=100.00"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # for the shared package
sys.path.insert(0, str(ROOT / "src"))

from api import config as _config  # noqa: F401,E402  (loads config/.env)
from agents.verifier import VerifierMatchingAgent  # noqa: E402
from integrations.sap_odata import ODataConfig, ODataSAPReader  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--po", required=True)
    p.add_argument("--amount", help="invoice total")
    p.add_argument("--supplier", default="", help="SAP vendor number")
    p.add_argument("--invoice-number", default="")
    p.add_argument("--currency", default="")
    p.add_argument("--company-code", default="")
    p.add_argument(
        "--ses", default="", help="service entry sheet number the invoice refers to"
    )
    p.add_argument(
        "--line",
        action="append",
        default=[],
        help='"description=amount", repeat for more lines',
    )
    args = p.parse_args()

    config = ODataConfig.from_env()
    missing = config.missing_settings()
    if not config.enabled or missing:
        print(
            "SAP_ODATA is not ready:",
            "set SAP_ODATA_ENABLED=true" if not config.enabled else "",
            ", ".join(missing),
        )
        return 2

    lines = []
    for raw in args.line:
        description, _, amount = raw.rpartition("=")
        lines.append({"description": description, "total_amount": amount})
    invoice = {
        "po_number": args.po,
        "total_amount": args.amount,
        "supplier_id": args.supplier,
        "invoice_number": args.invoice_number,
        "currency": args.currency,
        "company_code": args.company_code,
        "service_entry_sheet": args.ses,
        "line_items": lines,
    }

    result = VerifierMatchingAgent(sap_reader=ODataSAPReader(config)).run(invoice)
    print(f"\nOVERALL: {result['result']}   reasons: {result['reason_codes'] or '-'}")
    print(f"missing evidence: {result['missing_evidence'] or '-'}\n")
    for name, check in result["checks"].items():
        print(
            f"[{check['status']:<14}] {name:<9} reasons: {check['reason_codes'] or '-'}"
        )
    print(f"\nSTEPS (overall success: {result['success']})")
    for step in result["steps"]:
        flag = "true " if step["success"] else "false"
        print(f"  [{flag}] {step['label']:<16} {step['status']:<16} {step['message']}")
    print("\nFull detail:")
    print(json.dumps(result["checks"], indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
