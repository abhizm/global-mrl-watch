import os
import gzip
import json
import csv
import io
import re
import time
import datetime
import pathlib
import requests
from bs4 import BeautifulSoup
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from urllib.parse import urljoin
from decimal import Decimal, InvalidOperation

VERSION = '1.1.6'
P = pathlib.Path('docs/data')
S = pathlib.Path('snapshots')
P.mkdir(parents=True, exist_ok=True)
S.mkdir(exist_ok=True)
DASHBOARD = 'https://abhizm.github.io/global-mrl-watch/'
EU_API = ('https://api.datalake.sante.service.ec.europa.eu/'
          'sante/pesticides/pesticide-residues-mrls-download'
          '?language_code=EN&format=json&api-version=v3.0')
SOURCES = {
    'FSSAI notifications': 'https://fssai.gov.in/food-law/notifications',
    'FSSAI amendments': 'https://fssai.gov.in/food-law/regulations/amendments/contaminants-toxins',
    'EU legislation': 'https://food.ec.europa.eu/plants/pesticides/maximum-residue-levels/eu-legislation-mrls_en',
    'Codex': 'https://codex.fao.org/codex-texts/codex-online-databases/pesticides-residues',
    'Codex pesticide index': 'https://www.fao.org/fao-who-codexalimentarius/codex-texts/dbs/pestres/pesticides/en/'
}
FIELDS = 'date authority type pesticide commodity old new unit effective_date reference source review details impact'.split()


def load(p, default):
    if not p.exists():
        return default
    if p.suffix == '.gz':
        with gzip.open(p, 'rt', encoding='utf-8') as f:
            return json.load(f)
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, data):
    tmp = p.with_suffix(p.suffix + '.tmp')
    if p.suffix == '.gz':
        with gzip.open(tmp, 'wt', encoding='utf-8', compresslevel=6) as f:
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        if tmp.stat().st_size >= 95 * 1024 * 1024:
            tmp.unlink()
            raise ValueError('Compressed snapshot exceeds repository size safeguard')
    else:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding='utf-8')
    tmp.replace(p)


def clean(value):
    return '' if value is None else ' '.join(str(value).split())


def fetch(url):
    for attempt in range(4):
        try:
            r = requests.get(url, timeout=(20, 120), headers={'User-Agent': 'GlobalMRLWatch/1.1 regulatory monitoring', 'Accept': '*/*', 'Accept-Language': 'en-US,en;q=0.9'})
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                delay = 10 * 2 ** attempt
                retry = r.headers.get('Retry-After', '')
                if retry.isdigit():
                    delay = max(delay, int(retry))
                r.close()
                if delay > 120:
                    raise RuntimeError('Server requests extended retry delay; deferred')
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 3:
                raise
            time.sleep(10 * 2 ** attempt)
    raise RuntimeError('Request unsuccessful')


def compare(old, new):
    return [(k, old.get(k), new.get(k)) for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]


def teams_payload(alerts):
    return {'type': 'message', 'attachments': [{'contentType': 'application/vnd.microsoft.card.adaptive', 'contentUrl': None, 'content': {'$schema': 'http://adaptivecards.io/schemas/adaptive-card.json', 'type': 'AdaptiveCard', 'version': '1.2', 'body': [{'type': 'TextBlock', 'text': 'Global MRL Watch | Monitoring alert', 'weight': 'Bolder', 'size': 'Medium', 'wrap': True}, {'type': 'TextBlock', 'text': f'{len(alerts)} monitoring events. Changes are candidates, not verified legal revisions.', 'wrap': True}, {'type': 'TextBlock', 'text': '\n'.join('- ' + str(a)[:400] for a in alerts[:15]), 'wrap': True}, {'type': 'TextBlock', 'text': 'Review official evidence before changing LIMS.', 'wrap': True}], 'actions': [{'type': 'Action.OpenUrl', 'title': 'Open MRL Dashboard', 'url': DASHBOARD}]}}]}


def send_teams(webhook, alerts):
    if not webhook.startswith('https://'):
        return False
    try:
        r = requests.post(webhook, json=teams_payload(alerts), timeout=30, allow_redirects=False)
        return 200 <= r.status_code < 300
    except requests.RequestException:
        return False


def event(now, authority, event_type, source, **kwargs):
    record = dict.fromkeys(FIELDS, '')
    record.update(date=now, authority=authority, type=event_type, source=source, review='Awaiting verification', impact='Review official evidence before LIMS changes')
    record.update(kwargs)
    return record


def extract_fssai_page(name, url):
    from playwright.sync_api import sync_playwright
    from urllib.parse import urlparse

    links = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        try:
            page = browser.new_page(
                locale="en-IN",
                accept_downloads=False
            )

            response = page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=90000
            )

            if response is None or response.status != 200:
                raise ValueError("FSSAI HTTP request failed")

            page.wait_for_function(
                """() => Array.from(
                    document.querySelectorAll('a[href]')
                ).some(a => a.href.toLowerCase().includes('.pdf'))""",
                timeout=60000
            )

            page.wait_for_timeout(5000)

            body = page.locator("body").inner_text()

            for href in page.locator("a[href]").evaluate_all(
                "(elements) => elements.map(a => a.href)"
            ):
                parsed = urlparse(href)

                if parsed.hostname not in (
                    "fssai.gov.in",
                    "www.fssai.gov.in"
                ):
                    continue

                if parsed.path.lower().endswith(".pdf"):
                    title = parsed.path.split("/")[-1]
                    links.add((title, href))

            if len(body) < 300:
                raise ValueError("Unexpected short FSSAI page")

            if not links:
                raise ValueError("No FSSAI PDF links found")

            if name == "FSSAI amendments" and len(links) < 17:
                raise ValueError(
                    "Incomplete FSSAI amendment list"
                )

        finally:
            browser.close()

    return {
        "text": "",
        "links": [list(x) for x in sorted(links)]
    }


def extract_page(name, url):
    if name.startswith("FSSAI"):
        return extract_fssai_page(name, url)
              
    r = fetch(url)
    soup = BeautifulSoup(r.content, 'html.parser')
    main = soup.find('main') or soup.find('body')
    if not main:
        raise ValueError('No page content found')
    for tag in main.select('script,style,nav,footer,header,noscript'):
        tag.decompose()
    body = clean(main.get_text(' ', strip=True))
    if len(body) < 300:
        raise ValueError('Unexpected short page')
    if any(x in body[:500].lower() for x in ('just a moment', 'verify you are human', 'access denied', 'request blocked')):
        raise ValueError('Access restriction or challenge page')
    links = set()
    for a in main.select('a[href]'):
        title = clean(a.get_text(' ', strip=True))
        href = urljoin(r.url, a['href'])
        if name == 'FSSAI notifications':
            parent = a.find_parent('tr')
            if parent:
                title = clean(parent.get_text(' ', strip=True))
            if not re.search(r'pesticid|insecticid|residu|contaminant|\bmrl', title, re.I):
                continue
        if title and href.startswith(('https://', 'http://')):
            links.add((title, href))
    if name == 'FSSAI notifications':
        if not links:
            raise ValueError('No relevant notification links. Check website structure.')
        body = ''
    return {'text': body, 'links': [list(x) for x in sorted(links)]}

def classify_pdf(filename, text):
    body = clean(text)
    combined = filename + ' ' + body
    relevant = bool(re.search(r'pesticid|insecticid|fungicid|herbicid|कीटनाशक', combined, re.I))
    final = bool(re.search(r'hereby\s+makes|makes\s+the\s+following\s+regulations|objections.{0,250}have\s+been\s+considered|निम्नलिखित\s+विनियम\s+बनाता', body, re.I))
    draft = bool(re.search(r'\bdraft\b|मसौदा|प्रारूप', filename + ' ' + body[:5000], re.I))
    category = ('Final regulation candidate' if final else
                'Draft candidate' if draft else 'Unclassified regulation candidate')
    if re.search(r'\bcorrigendum\b|शुद्धिपत्र', filename + ' ' + body[:800], re.I):
        category = 'Correction candidate'
    elif re.search(r'\bwithdrawal\b|\bwithdrawn\b', filename + ' ' + body[:800], re.I):
        category = 'Withdrawal candidate'
    publication = ''
    months = 'January February March April May June July August September October November December'.split()
    pattern = r'New\s+Delhi\s*,?\s*(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(' + '|'.join(months) + r')\s*,?\s*(\d{4})'
    match = re.search(pattern, body, re.I)
    if match:
        try:
            publication = datetime.date(int(match[3]), months.index(match[2].title())+1, int(match[1])).isoformat()
        except ValueError:
            pass
    effective = ''
    match = re.search(r'(?:come into force|shall apply|take effect)\s+(?:with effect from\s+|on\s+|from\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(' + '|'.join(months) + r')\s*,?\s*(\d{4})', body, re.I)
    if match:
        try:
            effective = datetime.date(int(match[3]), months.index(match[2].title())+1, int(match[1])).isoformat()
        except ValueError:
            pass
    return relevant, category, publication, effective


def technical(now, source, message, **extra):
    path = P / 'technical_log.json'
    rows = load(path, [])
    rows.append(dict(date=now, source=source, message=message, **extra))
    save(path, rows)


def monitor_fssai_pdfs(name, current, now, history, alerts):
    import hashlib
    from pypdf import PdfReader
    from urllib.parse import unquote

    path = S / (name.replace(' ', '_') + '_pdf_index.json')
    old = load(path, None)
    index = dict(old or {})
    checked = 0
    relevant = 0
    failed = 0

    for title, url in current['links']:
        filename = unquote(title)

        # Ignore public comment submission templates.
        if re.search(
            r'format.*comment|format.*suggestion',
            filename, re.I
        ):
            continue

        try:
            response = fetch(url)
            content = response.content

            if not content.startswith(b'%PDF-'):
                raise ValueError('Invalid PDF response')

            if len(content) > 30 * 1024 * 1024:
                raise ValueError('PDF exceeds size limit')

            digest = hashlib.sha256(content).hexdigest()
            checked += 1

            previous = index.get(url)

            if previous and previous.get('sha256') == digest and previous.get('classifier_version') == VERSION:
                if previous.get('relevant'):
                    relevant += 1
                continue

            import subprocess
            import tempfile

            reader = PdfReader(io.BytesIO(content))
            extracted_pages = []

            with tempfile.TemporaryDirectory() as temp_dir:
                pdf_path = pathlib.Path(temp_dir) / 'document.pdf'
                pdf_path.write_bytes(content)

                for page_no, page in enumerate(reader.pages, start=1):
                    page_text = page.extract_text() or ''

                    if len(page_text.strip()) < 100:
                        print(f'OCR required for {filename}, page {page_no}')
                        image_path = pathlib.Path(temp_dir) / f'page_{page_no}'

                        subprocess.run([
                            'pdftoppm', '-f', str(page_no),
                            '-l', str(page_no), '-r', '300',
                            '-png', '-singlefile',
                            str(pdf_path), str(image_path)
                        ], check=True, timeout=120)

                        result = subprocess.run([
                            'tesseract', str(image_path) + '.png',
                            'stdout', '-l', 'eng+hin', '--psm', '3'
                        ], capture_output=True, text=True,
                           check=True, timeout=180)

                        if len(result.stdout.strip()) > len(page_text.strip()):
                            page_text = result.stdout

                        if not page_text.strip():
                            raise ValueError(f'Unreadable PDF page {page_no}')

                    extracted_pages.append(page_text)

            text = '\n'.join(extracted_pages)

            if len(text.strip()) < 100:
                raise ValueError('PDF remains unreadable after OCR')

            is_relevant, category, publication, effective = classify_pdf(filename, text)
            unchanged = bool(previous and previous.get('sha256') == digest)
            # Preserve original baseline; reclassifying unchanged files is not a new event.
            baseline_date = (old or {}).get('__baseline__', {}).get('date', '')
            if not baseline_date:
                dates = [v.get('checked_at', '')[:10] for v in (old or {}).values() if v.get('checked_at')]
                baseline_date = min(dates) if dates else now[:10]
            historical = bool(publication and publication < baseline_date)
            evidence = S / 'fssai_evidence'
            evidence.mkdir(exist_ok=True)
            (evidence / (digest + '.txt')).write_text(text, encoding='utf-8')

            index[url] = {
                'sha256': digest,
                'title': filename,
                'relevant': is_relevant,
                'category': category,
                'pages': len(reader.pages),
                'checked_at': now,
                'classifier_version': VERSION,
                'publication_date_candidate': publication,
                'effective_date_candidate': effective
            }

            if is_relevant:
                relevant += 1

                if old is not None and not unchanged and (previous or not historical):
                    change = (
                        'Revised PDF'
                        if previous
                        else 'New PDF'
                    )

                    history.append(event(
                        now,
                        'FSSAI',
                        change + ' - ' + category,
                        url,
                        reference=filename,
                        effective_date=effective,
                        details=f'Publication date candidate: {publication or "Unknown"}; {category}. Review official PDF. SHA256: {digest}',
                        impact=(
                            'Verify pesticide, commodity, '
                            'MRL and effective date before '
                            'updating LIMS'
                        )
                    ))

                    alerts.append(
                        f'FSSAI: {change} | '
                        f'{category} | {filename}'
                    )

        except Exception as error:
            failed += 1
            print(f'FSSAI PDF failed: {filename}: {error}')
            technical(now, name, 'PDF processing failed', url=url, error=str(error))

    if "__baseline__" not in index:
        dates = [v.get("checked_at", "")[:10] for v in (old or {}).values() if v.get("checked_at")]
        index["__baseline__"] = {"date": min(dates) if dates else now[:10]}
    save(path, index)

    result = (
        f'{checked} PDFs checked; '
        f'{relevant} relevant; '
        f'{failed} failed'
    )

    if old is None:
        result = 'PDF baseline created; ' + result

    return result



def monitor_page(name, url, now, history, alerts):
    current = extract_page(name, url)
    if name.startswith('FSSAI'):
        return monitor_fssai_pdfs(
            name, current, now, history, alerts
        )
                        
    path = S / (name.replace(' ', '_') + '_v11.json')
    old = load(path, None)
    if old is not None and old != current:
        previous = {tuple(x) for x in old['links']}
        updated = {tuple(x) for x in current['links']}
        added, removed = sorted(updated - previous), sorted(previous - updated)
        for title, link in added:
            kind = 'Draft notification candidate' if re.search(r'\bdraft\b', title, re.I) else 'New document or link candidate'
            history.append(event(now, name, kind, link, reference=title, details=title))
        if not added or removed:
            technical(now, name, 'Page text or links changed; not a confirmed MRL revision', added_links=added, removed_links=removed)
        if added:
            alerts.append(f'{name}: {len(added)} new link candidates; verify official evidence.')
    save(path, current)
    return 'Baseline created' if old is None else 'Checked'


def decode_api_records(text):
    text = text.strip().lstrip('\ufeff')
    if not text:
        raise ValueError('Empty API response')
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for field in ('data', 'results', 'items', 'value'):
            if isinstance(data.get(field), list):
                if data.get('nextLink') or data.get('@odata.nextLink'):
                    raise ValueError('Paginated response not supported')
                return data[field]
        if 'pesticide_residue_id' in data:
            return [data]
    raise ValueError('Unknown EU API response format')


def normalize_mrl(value):
    value = clean(value)
    star = value.endswith('*')
    try:
        number = Decimal(value.rstrip('*').strip())
        if not number.is_finite() or number < 0:
            raise ValueError('Invalid MRL value')
        return format(number.normalize(), 'f') + ('*' if star else '')
    except InvalidOperation:
        return value


def group_eu(rows):
    groups = {}
    counts = {'null_mrl_rows': 0, 'applicable_rows': 0, 'historical_rows': 0, 'other_status_rows': 0, 'duplicate_rows': 0}
    for row in rows:
        required = ('pesticide_residue_id', 'product_code', 'pesticide_residue_name', 'product_name', 'mrl_value', 'applicability', 'applicability_text')
        if not isinstance(row, dict) or any(k not in row for k in required):
            raise ValueError('Missing EU schema fields')
        if not all(clean(row[k]) for k in required[:4]):
            raise ValueError('Missing EU identity fields')
        status = clean(row['applicability_text']).lower()
        code = clean(row['applicability'])
        if status == 'applicable' and code in ('1', '1.0'):
            scope = 'applicable'
        elif status == 'no longer applicable' and code in ('2', '2.0'):
            scope = 'historical'
        else:
            scope = 'other_status'
        counts[scope + '_rows'] += 1
        mrl = normalize_mrl(row['mrl_value'])
        if not mrl:
            counts['null_mrl_rows'] += 1
        key = json.dumps([scope, clean(row['pesticide_residue_id']), clean(row['product_code'])], ensure_ascii=False)
        # Keep all regulatory variants, including null values and footnotes.
        variant = {k: clean(row.get(k)) for k in ('pesticide_residue_name','product_name','application_date','regulation_number','regulation_url','included_in_annex','pesticide_residue_version_nbr','original_pesticide_residue_id','pesticide_residue_footnote','footnote_text','mrl_lod','mrl_value_only','applicability','applicability_text','voted_date')}
        variant['mrl'] = mrl
        token = json.dumps(variant, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        bucket = groups.setdefault(key, set())
        if token in bucket:
            counts['duplicate_rows'] += 1
        bucket.add(token)
    result = {}
    for key, tokens in groups.items():
        variants = [json.loads(t) for t in sorted(tokens)]
        values = sorted({v['mrl'] for v in variants if v['mrl']})
        null_present = any(not v['mrl'] for v in variants)
        def joined(field):
            return ' | '.join(sorted({v[field] for v in variants if v[field]}))
        sources = sorted({v['regulation_url'] for v in variants if v['regulation_url']})
        result[key] = dict(pesticide=joined('pesticide_residue_name'), commodity=joined('product_name'), mrl=' | '.join(values), unit='mg/kg', effective_date=joined('application_date'), reference=joined('regulation_number'), source=sources[0] if len(sources)==1 else EU_API, variants=variants, null_present=null_present, scope=json.loads(key)[0])
    counts['groups'] = len(result)
    counts['ambiguous_applicable_groups'] = sum(v['scope']=='applicable' and (len({x['mrl'] for x in v['variants']})>1) for v in result.values())
    return result, counts


def eu_records():
    rows = decode_api_records(fetch(EU_API).content.decode('utf-8-sig'))
    try:
        result, counts = group_eu(rows)
        if len(rows) < 100000 or counts['applicable_rows'] < 10000:
            raise ValueError('Unexpectedly small EU dataset')
    except Exception as exc:
        save(P / 'eu_debug.json', {'status':'Validation failed; baseline retained','total_api_rows':len(rows),'error':str(exc)})
        raise
    save(P / 'eu_debug.json', {'status':'Grouped successfully; ambiguous values require review','total_api_rows':len(rows), **counts})
    return result


def csv_records(authority):
    url = os.getenv(authority.upper() + '_CSV_URL', '').strip()
    local = pathlib.Path('inputs') / (authority + '.csv')
    if not url and not local.exists():
        return None
    text = fetch(url).content.decode('utf-8-sig') if url else local.read_text(encoding='utf-8-sig')
    result = {}
    for row in csv.DictReader(io.StringIO(text)):
        record = {k: clean(row.get(k)) for k in ('pesticide', 'commodity', 'unit', 'effective_date', 'reference', 'source', 'residue_definition', 'qualifier')}
        record['mrl'] = normalize_mrl(row.get('mrl'))
        key = json.dumps([record[k] for k in ('pesticide', 'commodity', 'residue_definition', 'qualifier')], ensure_ascii=False)
        if not all(record[k] for k in ('pesticide', 'commodity', 'mrl', 'unit', 'source')) or key in result:
            raise ValueError('Incomplete CSV record or duplicate key')
        result[key] = record
    if not result:
        raise ValueError('Empty numeric dataset')
    return result


def classify(a, b):
    if a is None:
        return 'Added record candidate'
    if b is None:
        return 'Missing record candidate'
    if 'variants' in a or 'variants' in b:
        if a.get('scope') != 'applicable' or b.get('scope') != 'applicable':
            return 'Historical or other status metadata candidate'
        if a.get('null_present') or b.get('null_present') or ' | ' in a['mrl'] or ' | ' in b['mrl']:
            return 'Ambiguous or unavailable MRL candidate'
    if a['unit'] != b['unit']:
        return 'Unit changed candidate'
    if a['mrl'] != b['mrl']:
        if a['mrl'].endswith('*') != b['mrl'].endswith('*'):
            return 'LOQ qualifier changed candidate'
        try:
            old, new = Decimal(a['mrl'].rstrip('*')), Decimal(b['mrl'].rstrip('*'))
            if new < old:
                return 'MRL reduced candidate'
            if new > old:
                return 'MRL increased candidate'
        except InvalidOperation:
            pass
        return 'MRL value changed candidate'
    return 'Record metadata changed candidate'


def monitor_numeric(authority, now, history, alerts):
    current = csv_records(authority)
    mode = 'csv'
    if current is None and authority == 'EU':
        current, mode = eu_records(), 'api'
    if current is None:
        return 'Not configured: verified numerical dataset required'
    path = S / (authority + '_numeric_v11_' + mode + '.json')
    if authority == 'EU' and mode == 'api':
        path = S / 'EU_numeric_v114_api.json.gz'
    old = load(path, None)
    if old and authority == 'EU' and mode == 'api':
        for scope in ('applicable', 'historical', 'other_status'):
            before = sum(v.get('scope') == scope for v in old.values())
            after = sum(v.get('scope') == scope for v in current.values())
            if before and after < .95 * before:
                raise ValueError('EU scope reduced by more than 5%: ' + scope)
    if old and len(current) < .95 * len(old):
        raise ValueError('Dataset reduced by more than 5%; previous baseline retained')
    changes = 0
    if old is not None:
        for key, a, b in compare(old, current):
            v = b or a
            kind = classify(a, b)
            history.append(event(now, authority, kind, v['source'], pesticide=v['pesticide'], commodity=v['commodity'], old=a['mrl'] if a else '', new=b['mrl'] if b else '', unit=v['unit'], effective_date=v['effective_date'], reference=v['reference'], details=json.dumps({'previous': a, 'current': b}, ensure_ascii=False), impact='Verify legal effective date, residue definition, LOQ and LIMS specification'))
            changes += 1
            if v.get('scope', 'applicable') == 'applicable' and kind != 'Record metadata changed candidate':
                alerts.append(f"{authority}: {v['pesticide']} / {v['commodity']} | {a['mrl'] if a else 'NEW'} -> {b['mrl'] if b else 'MISSING'} {v['unit']}")
    save(path, current)
    return f'Baseline created: {len(current):,} records ({mode})' if old is None else f'{len(current):,} records checked; {changes:,} candidate changes'


def safe(value):
    value = '' if value is None else str(value)
    return "'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r')) else value


def export_history(history):
    save(P / 'history.json', history)
    with (P / 'history.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for row in history:
            writer.writerow({k: safe(row.get(k, '')) for k in FIELDS})
    wb = Workbook()
    ws = wb.active
    ws.title = 'MRL changes'
    ws.append(FIELDS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='122C40')
    for row in history:
        ws.append([safe(row.get(k, ''))[:32767] for k in FIELDS])
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for column, width in zip('ABCDEFGHIJKLMN', [28,24,38,40,32,15,15,12,20,45,65,26,70,50]):
        ws.column_dimensions[column].width = width
    wb.save(P / 'history.xlsx')


def main():
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    history = load(P / 'history.json', [])
    # Preserve known false positives in a separate audit archive, not the active alert table.
    archived = load(P / 'archived_alerts.json', [])
    active = []
    for row in history:
        honey = row.get('authority') == 'FSSAI' and 'Notification_Antibiotics_Honey(23_12_14).pdf' in row.get('reference', '')
        empty_codex = False
        if row.get('authority') == 'Codex' and row.get('type') == 'Source page changed':
            try:
                detail = json.loads(row.get('details', ''))
                empty_codex = detail == {'added_links': [], 'removed_links': []}
            except (ValueError, TypeError):
                pass
        if honey or empty_codex:
            item = dict(row, archive_reason='Historical antibiotic regulation' if honey else 'Technical page change only')
            if item not in archived:
                archived.append(item)
        else:
            active.append(row)
    save(P / 'archived_alerts.json', archived)
    history = active
    status, alerts = [], []
    previous_status = {r['source']: r['status'] for r in load(P / 'status.json', [])}
    def record_status(name, result):
        status.append(dict(source=name, status=result, date=now))
        print(f'{name}: {result}')
    def report_failure(name, error):
        message = 'FAILED: ' + str(error)[:500]
        record_status(name, message)
        if message != previous_status.get(name, ''):
            alerts.append(name + ' | ' + message)
    for name, url in SOURCES.items():
        try:
            record_status(name, monitor_page(name, url, now, history, alerts))
            if previous_status.get(name, '').startswith('FAILED'):
                alerts.append(name + ': monitoring recovered')
        except Exception as error:
            report_failure(name, error)
        time.sleep(3)
    for authority in ('EU', 'FSSAI', 'Codex'):
        name = authority + ' numeric comparison'
        try:
            record_status(name, monitor_numeric(authority, now, history, alerts))
        except Exception as error:
            report_failure(name, error)
    export_history(history)
    webhook = os.getenv('TEAMS_WEBHOOK_URL', '')
    if os.getenv('TEAMS_TEST', 'false').lower() == 'true':
        alerts.insert(0, 'TEST: Global MRL Watch V1.1.6 Teams connection check. Not a regulatory update.')
    if alerts and webhook:
        success = send_teams(webhook, alerts)
        record_status('Microsoft Teams', 'Notification accepted' if success else 'FAILED: Delivery unsuccessful')
        if not success:
            print('::warning::Teams delivery failed')
    elif not webhook:
        record_status('Microsoft Teams', 'Webhook not configured')
    else:
        record_status('Microsoft Teams', 'No new alerts')
    save(P / 'status.json', status)
    print('Global MRL Watch V1.1.6 completed')


if __name__ == '__main__':
    main()
