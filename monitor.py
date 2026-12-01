import os
import json
import csv
import io
import re
import time
import hashlib
import datetime
import pathlib
import requests

from bs4 import BeautifulSoup
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from urllib.parse import urljoin
from decimal import Decimal, InvalidOperation

VERSION = "1.1"

P = pathlib.Path("docs/data")
P.mkdir(parents=True, exist_ok=True)

S = pathlib.Path("snapshots")
S.mkdir(exist_ok=True)

DASHBOARD = "https://abhizm.github.io/global-mrl-watch/"

EU_API = (
    "https://api.datalake.sante.service.ec.europa.eu/"
    "sante/pesticides/pesticide-residues-mrls-download"
    "?language_code=EN&format=json&api-version=v3.0"
)

SOURCES = {
    "FSSAI notifications":
        "https://fssai.gov.in/food-law/notifications",

    "FSSAI amendments":
        "https://fssai.gov.in/food-law/regulations/"
        "amendments/contaminants-toxins",

    "EU legislation":
        "https://food.ec.europa.eu/plants/pesticides/"
        "maximum-residue-levels/eu-legislation-mrls_en",

    "Codex":
        "https://codex.fao.org/codex-texts/"
        "codex-online-databases/pesticides-residues",

    "Codex pesticide index":
        "https://www.fao.org/fao-who-codexalimentarius/"
        "codex-texts/dbs/pestres/pesticides/en/"
}

FIELDS = [
    "date", "authority", "type",
    "pesticide", "commodity",
    "old", "new", "unit",
    "effective_date", "reference",
    "source", "review", "details", "impact"
]


def load(p, default):
    if p.exists():
        return json.loads(
            p.read_text(encoding="utf-8")
        )
    return default


def save(p, data):
    temp = p.with_suffix(p.suffix + ".tmp")

    temp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            sort_keys=True
        ),
        encoding="utf-8"
    )

    temp.replace(p)


def clean(value):
    if value is None:
        return ""

    return " ".join(str(value).split())


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True
        ).encode("utf-8")
    ).hexdigest()


def fetch(url):
    headers = {
        "User-Agent":
            "GlobalMRLWatch/1.1 regulatory monitoring",
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9"
    }

    retry_codes = {
        429, 500, 502, 503, 504
    }

    for attempt in range(4):
        try:
            r = requests.get(
                url,
                headers=headers,
                timeout=(20, 120)
            )

            if (
                r.status_code in retry_codes
                and attempt < 3
            ):
                retry_after = r.headers.get(
                    "Retry-After", ""
                )

                delay = 10 * (2 ** attempt)

                if retry_after.isdigit():
                    delay = max(
                        delay, int(retry_after)
                    )

                r.close()

                # Avoid excessive requests when the
                # server requests a long retry delay.
                if delay > 120:
                    raise RuntimeError(
                        "Server requests extended "
                        "retry delay; deferred"
                    )

                time.sleep(delay)
                continue

            r.raise_for_status()
            return r

        except (
            requests.Timeout,
            requests.ConnectionError
        ):
            if attempt == 3:
                raise

            time.sleep(10 * (2 ** attempt))

    raise RuntimeError("Request unsuccessful")


def compare(old, new):
    return [
        (k, old.get(k), new.get(k))
        for k in sorted(old.keys() | new.keys())
        if old.get(k) != new.get(k)
    ]


def teams_payload(alerts):
    messages = []

    for alert in alerts[:15]:
        messages.append(
            "- " + str(alert)[:400]
        )

    if len(alerts) > 15:
        messages.append(
            f"And {len(alerts) - 15} more events."
        )

    return {
        "type": "message",
        "attachments": [
            {
                "contentType":
                    "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema":
                        "http://adaptivecards.io/schemas/"
                        "adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.2",
                    "body": [
                        {
                            "type": "TextBlock",
                            "text":
                                "GLOBAL MRL WATCH V1.1",
                            "weight": "Bolder",
                            "size": "Large",
                            "wrap": True
                        },
                        {
                            "type": "TextBlock",
                            "text":
                                f"Monitoring events: {len(alerts)}",
                            "weight": "Bolder",
                            "wrap": True
                        },
                        {
                            "type": "TextBlock",
                            "text": "\n".join(messages),
                            "wrap": True
                        },
                        {
                            "type": "TextBlock",
                            "text":
                                "Candidate changes only. "
                                "Verify official regulations "
                                "before updating LIMS.",
                            "wrap": True
                        }
                    ],
                    "actions": [
                        {
                            "type": "Action.OpenUrl",
                            "title": "Open MRL Dashboard",
                            "url": DASHBOARD
                        }
                    ]
                }
            }
        ]
    }


def send_teams(webhook, alerts):
    if not webhook.startswith("https://"):
        return False

    try:
        response = requests.post(
            webhook,
            json=teams_payload(alerts),
            timeout=30,
            allow_redirects=False
        )

        return 200 <= response.status_code < 300

    except requests.RequestException:
        return False


def event(now, authority, event_type, source, **kwargs):
    record = {field: "" for field in FIELDS}

    record.update({
        "date": now,
        "authority": authority,
        "type": event_type,
        "source": source,
        "review": "Awaiting verification",
        "impact":
            "Review official evidence before LIMS changes"
    })

    record.update(kwargs)

    return record


def extract_page(name, url):
    response = fetch(url)

    soup = BeautifulSoup(
        response.content,
        "html.parser"
    )

    main = soup.find("main") or soup.find("body")

    if not main:
        raise ValueError("No page content found")

    for tag in main.select(
        "script,style,nav,footer,header,noscript"
    ):
        tag.decompose()

    body = clean(main.get_text(" ", strip=True))

    if len(body) < 300:
        raise ValueError("Unexpected short page")

    blocked = [
        "just a moment",
        "verify you are human",
        "access denied",
        "request blocked"
    ]

    if any(
        word in body[:500].lower()
        for word in blocked
    ):
        raise ValueError(
            "Access restriction or challenge page"
        )

    links = set()

    for a in main.select("a[href]"):
        title = clean(a.get_text(" ", strip=True))
        href = urljoin(response.url, a["href"])

        if name == "FSSAI notifications":
            parent = a.find_parent("tr")

            if parent:
                title = clean(
                    parent.get_text(" ", strip=True)
                )

            if not re.search(
                r"pesticid|insecticid|residu|"
                r"contaminant|\bmrl",
                title,
                re.I
            ):
                continue

        if not title:
            continue

        if not href.startswith(
            ("https://", "http://")
        ):
            continue

        links.add((title, href))

    # Canonical lists prevent tuple/list false alerts.
    links = [
        list(item) for item in sorted(links)
    ]

    if name == "FSSAI notifications":
        if not links:
            raise ValueError(
                "No relevant notification links. "
                "Check website structure."
            )

        body = ""

    return {
        "text": body,
        "links": links
    }


def monitor_page(name, url, now, history, alerts):
    current = extract_page(name, url)

    path = S / (
        name.replace(" ", "_") + "_v11.json"
    )

    old = load(path, None)

    if old is not None and old != current:
        previous = {
            tuple(item) for item in old["links"]
        }

        updated = {
            tuple(item) for item in current["links"]
        }

        added = sorted(updated - previous)
        removed = sorted(previous - updated)

        for title, link in added:
            event_type = "New document or link candidate"

            if re.search(
                r"\bdraft\b", title, re.I
            ):
                event_type = "Draft notification candidate"

            history.append(
                event(
                    now,
                    name,
                    event_type,
                    link,
                    reference=title,
                    details=title
                )
            )

        if not added or removed:
            history.append(
                event(
                    now,
                    name,
                    "Source page changed",
                    url,
                    details=json.dumps({
                        "added_links": added,
                        "removed_links": removed
                    }, ensure_ascii=False)
                )
            )

        alerts.append(
            f"{name}: source changed. "
            f"{len(added)} added links; "
            f"{len(removed)} removed links."
        )

    save(path, current)

    if old is None:
        return "Baseline created"

    return "Checked"


def decode_api_records(text):
    text = text.strip().lstrip("\ufeff")

    if not text:
        raise ValueError("Empty API response")

    try:
        data = json.loads(text)

    except json.JSONDecodeError:
        data = [
            json.loads(line)
            for line in text.splitlines()
            if line.strip()
        ]

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for field in (
            "data", "results", "items", "value"
        ):
            if isinstance(data.get(field), list):
                if data.get("nextLink") or data.get(
                    "@odata.nextLink"
                ):
                    raise ValueError(
                        "Paginated response not supported"
                    )

                return data[field]

        if "pesticide_residue_id" in data:
            return [data]

    raise ValueError("Unknown EU API response format")


def normalize_mrl(value):
    value = clean(value)

    # Preserve LOQ markers and nonnumeric conditions.
    star = value.endswith("*")
    numeric = value.rstrip("*").strip()

    try:
        number = Decimal(numeric)

        if not number.is_finite() or number < 0:
            raise ValueError("Invalid MRL value")

        result = format(number.normalize(), "f")

        if star:
            result += "*"

        return result

    except InvalidOperation:
        return value


def eu_records():
    response = fetch(EU_API)

    rows = decode_api_records(
        response.content.decode("utf-8-sig")
    )

    result = {}

    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Unexpected API row")

        required = [
            "pesticide_residue_id",
            "pesticide_residue_name",
            "product_code",
            "product_name",
            "mrl_value"
        ]

        if any(key not in row for key in required):
            raise ValueError(
                "EU API schema changed; "
                "manual review required"
            )

        pest_id = clean(
            row["pesticide_residue_id"]
        )

        product_id = clean(row["product_code"])

        pesticide = clean(
            row["pesticide_residue_name"]
        )

        commodity = clean(row["product_name"])

        mrl = normalize_mrl(row["mrl_value"])

        if not all([
            pest_id, product_id,
            pesticide, commodity, mrl
        ]):
            raise ValueError(
                "Incomplete EU record"
            )

        # Retain every supplied API field to avoid
        # losing residue definitions and qualifiers.
        raw = {
            key: value
            for key, value in row.items()
        }

        record = {
            "pesticide": pesticide,
            "commodity": commodity,
            "mrl": mrl,
            "unit": "mg/kg",
            "effective_date": "",
            "reference": "",
            "source": EU_API,
            "raw": raw
        }

        key = json.dumps(
            [pest_id, product_id],
            ensure_ascii=False
        )

        # Do not silently discard conflicting records.
        if key in result and result[key] != record:
            raise ValueError(
                "Multiple records for EU key "
                + key
                + "; date or residue mapping required"
            )

        result[key] = record

    # Guard against incomplete or challenge responses.
    if len(result) < 10000:
        raise ValueError(
            f"Unexpectedly small EU dataset: "
            f"{len(result)} records"
        )

    return result


def csv_records(authority):
    url = os.getenv(
        authority.upper() + "_CSV_URL", ""
    ).strip()

    local = pathlib.Path("inputs") / (
        authority + ".csv"
    )

    if not url and not local.exists():
        return None

    if url:
        text = fetch(url).content.decode(
            "utf-8-sig"
        )
    else:
        text = local.read_text(
            encoding="utf-8-sig"
        )

    rows = csv.DictReader(io.StringIO(text))

    result = {}

    for row in rows:
        pesticide = clean(row.get("pesticide"))
        commodity = clean(row.get("commodity"))
        residue = clean(
            row.get("residue_definition")
        )
        qualifier = clean(row.get("qualifier"))

        record = {
            "pesticide": pesticide,
            "commodity": commodity,
            "mrl": normalize_mrl(row.get("mrl")),
            "unit": clean(row.get("unit")),
            "effective_date":
                clean(row.get("effective_date")),
            "reference":
                clean(row.get("reference")),
            "source": clean(row.get("source")),
            "residue_definition": residue,
            "qualifier": qualifier
        }

        key = json.dumps([
            pesticide,
            commodity,
            residue,
            qualifier
        ], ensure_ascii=False)

        if not all([
            pesticide,
            commodity,
            record["mrl"],
            record["unit"],
            record["source"]
        ]):
            raise ValueError(
                "Incomplete CSV record"
            )

        if key in result:
            raise ValueError(
                "Duplicate pesticide/commodity key"
            )

        result[key] = record

    if not result:
        raise ValueError("Empty numeric dataset")

    return result


def classify(a, b):
    if a is None:
        return "Added record candidate"

    if b is None:
        return "Missing record candidate"

    if a["unit"] != b["unit"]:
        return "Unit changed candidate"

    if a["mrl"] != b["mrl"]:
        try:
            old = Decimal(
                a["mrl"].rstrip("*").strip()
            )

            new = Decimal(
                b["mrl"].rstrip("*").strip()
            )

            if a["mrl"].endswith("*") != \
                    b["mrl"].endswith("*"):
                return "LOQ qualifier changed candidate"

            if new < old:
                return "MRL reduced candidate"

            if new > old:
                return "MRL increased candidate"

        except InvalidOperation:
            pass

        return "MRL value changed candidate"

    return "Record metadata changed candidate"


def monitor_numeric(
    authority,
    now,
    history,
    alerts
):
    current = csv_records(authority)

    mode = "csv"

    if current is None and authority == "EU":
        current = eu_records()
        mode = "api"

    if current is None:
        return (
            "Not configured: verified numerical "
            "dataset required"
        )

    path = S / (
        authority + "_numeric_v11_" + mode + ".json"
    )

    old = load(path, None)

    if old and len(current) < 0.95 * len(old):
        raise ValueError(
            "Dataset reduced by more than 5%; "
            "previous baseline retained"
        )

    changes = 0

    if old is not None:
        for key, a, b in compare(old, current):
            v = b or a

            event_type = classify(a, b)

            history.append(
                event(
                    now,
                    authority,
                    event_type,
                    v["source"],
                    pesticide=v["pesticide"],
                    commodity=v["commodity"],
                    old=a["mrl"] if a else "",
                    new=b["mrl"] if b else "",
                    unit=v["unit"],
                    effective_date=v["effective_date"],
                    reference=v["reference"],
                    details=json.dumps({
                        "previous": a,
                        "current": b
                    }, ensure_ascii=False),
                    impact=(
                        "Verify legal effective date, "
                        "residue definition, LOQ "
                        "and LIMS specification"
                    )
                )
            )

            changes += 1

            if (
                event_type
                != "Record metadata changed candidate"
            ):
                alerts.append(
                    f"{authority}: "
                    f"{v['pesticide']} / "
                    f"{v['commodity']} | "
                    f"{a['mrl'] if a else 'NEW'}"
                    f" -> "
                    f"{b['mrl'] if b else 'MISSING'} "
                    f"{v['unit']}"
                )

    save(path, current)

    if old is None:
        return (
            f"Baseline created: "
            f"{len(current):,} records ({mode})"
        )

    return (
        f"{len(current):,} records checked; "
        f"{changes:,} candidate changes"
    )


def safe(value):
    value = "" if value is None else str(value)

    if value.startswith(
        ("=", "+", "-", "@", "\t", "\r")
    ):
        return "'" + value

    return value


def export_history(history):
    save(P / "history.json", history)

    with (P / "history.csv").open(
        "w",
        encoding="utf-8-sig",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=FIELDS
        )

        writer.writeheader()

        for row in history:
            writer.writerow({
                key: safe(row.get(key, ""))
                for key in FIELDS
            })

    workbook = Workbook()
    ws = workbook.active
    ws.title = "MRL changes"

    ws.append(FIELDS)

    for cell in ws[1]:
        cell.font = Font(
            bold=True,
            color="FFFFFF"
        )

        cell.fill = PatternFill(
            "solid",
            fgColor="122C40"
        )

    for row in history:
        ws.append([
            safe(row.get(key, ""))[:32767]
            for key in FIELDS
        ])

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    widths = {
        "A": 28, "B": 24, "C": 38,
        "D": 40, "E": 32, "F": 15,
        "G": 15, "H": 12, "I": 20,
        "J": 45, "K": 65, "L": 26,
        "M": 70, "N": 50
    }

    for column, width in widths.items():
        ws.column_dimensions[column].width = width

    workbook.save(P / "history.xlsx")


def main():
    now = datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat()

    history = load(P / "history.json", [])
    status = []
    alerts = []

    previous_status = {
        row["source"]: row["status"]
        for row in load(P / "status.json", [])
    }

    def record_status(name, result):
        status.append({
            "source": name,
            "status": result,
            "date": now
        })

        print(f"{name}: {result}")

    def report_failure(name, error):
        message = "FAILED: " + str(error)[:500]

        record_status(name, message)

        previous = previous_status.get(name, "")

        # Alert when a new failure begins or changes.
        if message != previous:
            alerts.append(
                name + " | " + message
            )

    for name, url in SOURCES.items():
        try:
            result = monitor_page(
                name, url, now, history, alerts
            )

            record_status(name, result)

            if previous_status.get(
                name, ""
            ).startswith("FAILED"):
                alerts.append(
                    name + ": monitoring recovered"
                )

        except Exception as error:
            report_failure(name, error)

        time.sleep(3)

    for authority in ["EU", "FSSAI", "Codex"]:
        name = authority + " numeric comparison"

        try:
            result = monitor_numeric(
                authority,
                now,
                history,
                alerts
            )

            record_status(name, result)

        except Exception as error:
            report_failure(name, error)

    export_history(history)

    webhook = os.getenv(
        "TEAMS_WEBHOOK_URL", ""
    )

    test = os.getenv(
        "TEAMS_TEST", "false"
    ).lower() == "true"

    if test:
        alerts.insert(
            0,
            "TEST: Global MRL Watch V1.1 "
            "Teams connection check. "
            "Not a regulatory update."
        )

    if alerts and webhook:
        success = send_teams(webhook, alerts)

        record_status(
            "Microsoft Teams",
            "Notification accepted"
            if success else "FAILED: Delivery unsuccessful"
        )

        if not success:
            print(
                "::warning::Teams delivery failed"
            )

    elif not webhook:
        record_status(
            "Microsoft Teams",
            "Webhook not configured"
        )

    else:
        record_status(
            "Microsoft Teams",
            "No new alerts"
        )

    save(P / "status.json", status)

    print(
        "Global MRL Watch V1.1 completed"
    )


if __name__ == "__main__":
    main()
