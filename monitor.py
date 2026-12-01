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
        alerts.insert(0, 'TEST: Global MRL Watch V1.1.1 Teams connection check. Not a regulatory update.')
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
    print('Global MRL Watch V1.1.1 completed')


if __name__ == '__main__':
    main()
