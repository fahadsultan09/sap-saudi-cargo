import os
import sys
from pathlib import Path

# Tests never call the real SAP, whatever config/.env says (process env wins over .env).
os.environ["SAP_ODATA_ENABLED"] = "false"
# Existing tests check the agents' built-in wording; tests of the business wording load their own catalog.
os.environ["MESSAGES_FILE"] = ""

# Make src/ importable for every test module
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
