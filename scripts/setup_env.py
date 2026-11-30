"""Save local LeadSquared credentials exclusively in .env."""
import getpass
import json
from pathlib import Path
import os
import tempfile


def main():
    print("Save LeadSquared keys to this project's .env (hidden input).")
    access = getpass.getpass("Access Key: ").strip()
    secret = getpass.getpass("Secret Key: ").strip()
    if not access or not secret:
        raise SystemExit("Both keys are required. No changes saved.")
    from dotenv import dotenv_values
    target = Path(__file__).resolve().parents[1] / ".env"
    values = dict(dotenv_values(target))
    values.update(LEADSQUARED_ACCESS_KEY=access, LEADSQUARED_SECRET_KEY=secret)
    # JSON quoting is compatible with dotenv's double-quoted values.
    content = "".join(f"{key}={json.dumps(value or '')}\n" for key, value in values.items())
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".env.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print("Saved keys to .env. Refresh the dashboard; no server restart needed.")


if __name__ == "__main__":
    main()
