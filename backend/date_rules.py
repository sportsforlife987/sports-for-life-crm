"""Date parsing for the named LeadSquared CSV columns."""

import re
from datetime import datetime


DATE_COLUMNS = {
    "activitydate2", "activitydate4", "activitydate6",
    "created on", "activitydate", "lead follow up date time",
    "book trail date time", "trail followup date time",
    "trail reschedule date time", "registration follow up date",
    "payment follow up date time", "payment follow up", "modified on",
}
MONTHS = {
    name: number for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun",
         "jul", "aug", "sep", "oct", "nov", "dec"), start=1
    )
}


def is_date_column(header):
    return header.strip().casefold() in DATE_COLUMNS


def parse_source_date(value):
    """Parse the export's English month/day/year text without locale guessing.

    Return None for a blank cell. Raise ValueError for unsupported/invalid text.
    Preserve a time component if the source includes one.
    """
    text = value.strip()
    if not text:
        return None
    # Accept already-converted output, so running the tool again is safe.
    for pattern in ("%d-%m-%Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            pass
    match = re.fullmatch(
        r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})(?:\s+(.*))?", text
    )
    if not match or match[1][:3].casefold() not in MONTHS:
        raise ValueError(f"Unsupported date: {value!r}")
    date = datetime(int(match[3]), MONTHS[match[1][:3].casefold()], int(match[2]))
    time = match[4]
    if time:
        for pattern in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
            try:
                parsed = datetime.strptime(time.upper(), pattern)
                return date.replace(hour=parsed.hour, minute=parsed.minute, second=parsed.second)
            except ValueError:
                pass
        raise ValueError(f"Unsupported date/time: {value!r}")
    return date
