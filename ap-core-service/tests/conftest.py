import os

# Existing tests check the built-in wording; tests of the business wording load their own catalog.
os.environ["MESSAGES_FILE"] = ""
