# classify_invoice.py  (put this in the repo root, next to the triage/ folder)
import json
import sys

from dotenv import load_dotenv

load_dotenv()  # reads GEMINI_API_KEY etc. from .env

from triage.providers import make_classifier_client

if len(sys.argv) != 2:
    sys.exit("usage: python classify_invoice.py <file.pdf|file.png|file.jpg>")

client = make_classifier_client()
result = client.upload_and_process(sys.argv[1])
print(
    json.dumps(
        {
            k: result.get(k)
            for k in ("document_type", "confidence", "reason", "ai_parse_status")
        },
        indent=2,
    )
)
