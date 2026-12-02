from triage.extraction import get_engine

engine = get_engine()
job = engine.upload_and_process(
    file_path="C:/Users/Qist Bazar/Desktop/invoice-compare/invoices/6200017643IHYDCN260825002_CREDIT-NOTE_SAUDI_DEM_JULY2026_20260926133251.993_X.pdf"
)
print("sap status:", job["status"])

converted = engine.convert_results(job)

print("--- classification_extraction (names only) ---")
for e in converted["classification_extraction"]:
    print(e.get("name"), e.get("type"), e.get("confidence"))


print("--- invoice_source keys (values redacted) ---")
print(list(converted["invoice_source"].keys()))
