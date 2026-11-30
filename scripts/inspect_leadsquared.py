"""Read LeadSquared metadata and a small lead sample. No dependencies required."""
import csv
import getpass
import json
from pathlib import Path
import urllib.error
import urllib.request
from datetime import datetime

HOST = "https://api-in21.leadsquared.com/v2/"


def main():
    print("LeadSquared local inspection (read-only, up to 5 leads)")
    access = getpass.getpass("Access Key (hidden): ").strip()
    secret = getpass.getpass("Secret Key (hidden): ").strip()
    if not access or not secret:
        raise SystemExit("Both keys are required.")

    def request(endpoint, body=None):
        payload = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(HOST + endpoint, data=payload, headers={
            "x-LSQ-AccessKey": access, "x-LSQ-SecretKey": secret,
            "Content-Type": "application/json", "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # Do not print server responses that might echo credentials.
            raise RuntimeError(f"API returned HTTP {error.code}. Check credentials, permissions and API host.") from None
        except urllib.error.URLError:
            raise RuntimeError("Unable to connect to LeadSquared. Check your network and try again.") from None

    output = Path(__file__).resolve().parents[1] / "local_data" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output.mkdir(parents=True)

    def save(name, value):
        (output / name).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")

    print("Fetching lead field definitions...")
    metadata = request("LeadManagement.svc/LeadsMetaData.Get")
    save("lead_metadata.json", metadata)
    fields = metadata if isinstance(metadata, list) else []
    if fields:
        with (output / "lead_fields.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=["SchemaName", "DisplayName", "DataType"])
            writer.writeheader()
            for field in fields:
                if isinstance(field, dict):
                    writer.writerow({key: field.get(key, "") for key in writer.fieldnames})

    print("Fetching up to 5 recent leads...")
    leads = request("LeadManagement.svc/Leads.Get", {
        "Parameter": {"LookupName": "CreatedOn", "LookupValue": "1900-01-01 00:00:00", "SqlOperator": ">"},
        "Sorting": {"ColumnName": "CreatedOn", "Direction": "1"},
        "Paging": {"PageIndex": 1, "PageSize": 5},
    })
    save("sample_leads.json", leads)
    records = leads if isinstance(leads, list) else []
    names = sorted({key for row in records if isinstance(row, dict) for key in row})
    report = {
        "host": HOST, "metadata_field_count": len(fields),
        "sample_lead_count": len(records), "sample_field_names": names,
        "note": "Counts refer to this sample, not all leads. Raw JSON is authoritative if response structure differs. No credentials are saved.",
    }
    save("summary.json", report)
    print(f"Saved local results to: {output}")
    print(f"Metadata fields: {len(fields)} | Sample leads: {len(records)}")
    print("Sample field names: " + ", ".join(names))
    print("Raw lead data may contain personal information; keep local_data private.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
