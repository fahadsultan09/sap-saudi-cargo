import csv
from pathlib import Path

from triage.extraction import get_engine
from triage.runner import run_triage

FOLDER = Path("C:/Users/Qist Bazar/Desktop/invoice-compare/invoices")
OUT = Path("triage_batch_summary.csv")
FIELDS = [
    "file",
    "doc_type_guess",
    "extraction",
    "line_items",
    "review_required",
    "review_reason",
    "missing_fields",
    "confidence",
    "error",
]


def guess_type(name: str) -> str:
    # Stand-in for the AI classifier, which needs SAP AI Core credentials.
    n = name.upper()
    if "CREDIT" in n:
        return "credit_note"
    if "PAYMENT" in n:
        return "payment_advice"
    return "invoice"


engine = get_engine()
rows = []
for pdf in sorted(FOLDER.glob("*.pdf")):
    row = {"file": pdf.name, "doc_type_guess": guess_type(pdf.name)}
    try:
        job = engine.upload_and_process(file_path=str(pdf))
        conv = engine.convert_results(job)
        res = run_triage(
            classification_extraction=conv["classification_extraction"],
            detailed_extraction=conv["detailed_extraction"],
            line_items=conv["line_items"],
            file_name=pdf.name,
            ai_core_classification={"document_type": row["doc_type_guess"]},
        )
        row.update(
            extraction="ok",
            line_items=len(conv["line_items"]),
            review_required=res["review_required"],
            review_reason=res["review_reason"] or "",
            missing_fields=";".join(res["missing_fields"]),
            confidence=round(res["confidence"], 3),
            error="",
        )
    except Exception as exc:
        row.update(extraction="error", error=f"{type(exc).__name__}: {str(exc)[:200]}")
    rows.append(row)
    print(f"{pdf.name}: {row.get('extraction')} review={row.get('review_required')}")

with OUT.open("w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)

total = len(rows)
ok = sum(r["extraction"] == "ok" for r in rows)
review = sum(r.get("review_required") is True for r in rows)
print(f"\nTotal: {total}  extracted: {ok}  need review: {review}  errors: {total - ok}")
print(f"Summary written to {OUT.resolve()}")
