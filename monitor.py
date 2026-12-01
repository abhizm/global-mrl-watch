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

VERSION = '1.1.3'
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


def extract_page(name, url):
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


def monitor_page(name, url, now, history, alerts):
    current = extract_page(name, url)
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
            history.append(event(now, name, 'Source page changed', url, details=json.dumps({'added_links': added, 'removed_links': removed}, ensure_ascii=False)))
        alerts.append(f'{name}: source changed. {len(added)} added links; {len(removed)} removed links.')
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


def eu_records():
    rows = decode_api_records(fetch(EU_API).content.decode('utf-8-sig'))
    result = {}
    issues = []
    counts = {}
    def issue(reason, sample):
        counts[reason] = counts.get(reason, 0) + 1
        if counts[reason] <= 10:
            issues.append({"reason": reason, "sample": sample})
    for row in rows:
        required = ['pesticide_residue_id', 'pesticide_residue_name', 'product_code', 'product_name', 'mrl_value']
        if not isinstance(row, dict) or any(k not in row for k in required):
            issue('Missing required fields or invalid row', row)
            continue
        pest_id, product_id = clean(row['pesticide_residue_id']), clean(row['product_code'])
        pesticide, commodity = clean(row['pesticide_residue_name']), clean(row['product_name'])
        mrl = normalize_mrl(row['mrl_value'])
        if not all([pest_id, product_id, pesticide, commodity, mrl]):
            missing = [name for name, value in zip(required, [pest_id, pesticide, product_id, commodity, mrl]) if not value]
            issue('Incomplete: ' + ', '.join(missing), row)
            continue
        record = dict(pesticide=pesticide, commodity=commodity, mrl=mrl, unit='mg/kg', effective_date=clean(row.get('application_date')), reference=clean(row.get('regulation_number')), source=clean(row.get('regulation_url')) or EU_API, raw=row)
        key = json.dumps([pest_id, product_id, clean(row.get('included_in_annex')), clean(row.get('pesticide_residue_version_nbr')), clean(row.get('application_date')), clean(row.get('regulation_number'))], ensure_ascii=False)
        if key in result and result[key] != record:
            previous = result[key]
            fields = sorted(previous['raw'].keys() | row.keys())
            diagnostic = {
                'date': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                'key': key, 'total_api_rows': len(rows),
                'previous': previous, 'current': record,
                'different_raw_fields': {k: {'previous': previous['raw'].get(k), 'current': row.get(k)} for k in fields if previous['raw'].get(k) != row.get(k)}
            }
            issue('Conflicting key', diagnostic)
            continue
        result[key] = record
    if counts:
        save(P / 'eu_debug.json', {'status': 'Validation failed; baseline retained', 'total_api_rows': len(rows), 'unique_valid_records': len(result), 'issue_counts': counts, 'samples': issues})
        raise ValueError('EU validation issues: ' + str(sum(counts.values())) + '; see data/eu_debug.json')
    if len(result) < 10000:
        raise ValueError(f'Unexpectedly small EU dataset: {len(result)} records')
    debug = P / 'eu_debug.json'
    save(debug, {'status': 'Mapping completed', 'total_api_rows': len(rows), 'unique_records': len(result)})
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
        path = S / 'EU_numeric_v112_api.json.gz'
    old = load(path, None)
    if old and len(current) < .95 * len(old):
        raise ValueError('Dataset reduced by more than 5%; previous baseline retained')
    changes = 0
    if old is not None:
        for key, a, b in compare(old, current):
            v = b or a
            kind = classify(a, b)
            history.append(event(now, authority, kind, v['source'], pesticide=v['pesticide'], commodity=v['commodity'], old=a['mrl'] if a else '', new=b['mrl'] if b else '', unit=v['unit'], effective_date=v['effective_date'], reference=v['reference'], details=json.dumps({'previous': a, 'current': b}, ensure_ascii=False), impact='Verify legal effective date, residue definition, LOQ and LIMS specification'))
            changes += 1
            if kind != 'Record metadata changed candidate':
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
        alerts.insert(0, 'TEST: Global MRL Watch V1.1.3 Teams connection check. Not a regulatory update.')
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
    print('Global MRL Watch V1.1.3 completed')


if __name__ == '__main__':
    main()
