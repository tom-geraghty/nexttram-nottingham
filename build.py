"""Build the static NextTram site into public/.

Downloads the NET stop list from NaPTAN and NET's timetable from the Traveline
National Dataset (TNDS), works out every departure at every NET platform for the
next DAYS days (plus yesterday), and writes them as small JSON files the page reads directly.

Python 3.10+, standard library only (plus tzdata where the system has no zone data).

Timetable source, in order of preference:
  TNDS_FILE=path        a TNDS region zip, a folder of TransXChange XML files, or one XML file
  TNDS_USER, TNDS_PASS  log in to the TNDS FTP server and download TNDS_REGION (default EM.zip)
  neither               interim: bustimes.org's day timetable page for NET (itself built from
                        TNDS), one request per date, two seconds apart
Optional: TNDS_MATCH=regex limits which files in the zip are read (by name), to save time.
Stops: stops.csv beside this file if present, otherwise NaPTAN is downloaded.

The build fails loudly (non-zero exit) if any check in check_build() fails, so a
broken parse never replaces a working site.
"""
import csv, ftplib, io, json, os, re, shutil, sys, tempfile, time, zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'public'
UK = ZoneInfo('Europe/London')
DAYS = 21
NAPTAN = 'https://naptan.api.dft.gov.uk/v1/access-nodes?atcoAreaCodes=940&dataFormat=csv'
BANK_HOLIDAYS = 'https://www.gov.uk/bank-holidays.json'
TNDS_HOST, TNDS_DIR = 'ftp.tnds.basemap.co.uk', 'TNDSV2.5'
BUSTIMES = 'https://bustimes.org'
NET_PLATFORM = re.compile(r'9400ZZNO[A-Z0-9]+')

# Destinations passengers can see on NET trams. A destination not listed here fails the
# build, so a parsing mistake cannot invent one. Confirm against the real data and NET.
KNOWN_DESTINATIONS = {
    'Hucknall', 'Phoenix Park', 'Toton Lane', 'Clifton South',  # line ends
    'Shipstone Street', 'Nottingham Station', 'Wilkinson Street',  # short workings (Wilkinson Street: depot)
}
# Line ends. Trams there use either platform, so the frequency check treats each line
# end's platforms as one; elsewhere it checks every platform on its own.
TERMINI = {'Hucknall', 'Phoenix Park', 'Toton Lane', 'Clifton South'}
# The frequency check: on Monday to Saturday, no gap longer than MAX_GAP minutes between
# CHECK_FROM and CHECK_TO. NET's seasonal timetable runs every 10 minutes from 07:00 to
# 21:00, but trams are still building up to that frequency until about 07:30 (gaps of up to
# 18 minutes on Saturdays), so the check starts at 08:00.
CHECK_FROM, CHECK_TO, MAX_GAP = 8 * 60, 21 * 60, 15


class BuildError(Exception):
    pass


def get(url):
    req = Request(url, headers={'User-Agent': 'NextTram Nottingham static build/1.0', 'Accept': '*/*'})
    with urlopen(req, timeout=60) as r:
        return r.read()


# ---------------------------------------------------------------- stops (NaPTAN)

COMPASS = {'N': 'North', 'S': 'South', 'E': 'East', 'W': 'West',
           'NE': 'North-east', 'NW': 'North-west', 'SE': 'South-east', 'SW': 'South-west'}


def platform_label(code, indicator, bearing):
    """Readable fallback label; the page replaces it with 'Towards ...' once departures load."""
    m = re.search(r'\b(N|S|E|W|NE|NW|SE|SW)\s*-\s*bound\b', indicator, re.I)
    d = (m.group(1) if m else bearing.strip()).upper()
    if d in COMPASS:
        return COMPASS[d] + ' bound'
    m = re.search(r'(\d+)$', code)
    return f'Platform {m.group(1)}' if m else 'Platform'


def parse_stops(raw):
    """NET platforms from a NaPTAN CSV (or zip), active only, grouped by stop name."""
    if raw.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(next(n for n in z.namelist() if n.lower().endswith('stops.csv')))
    groups = {}
    for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        code = r.get('ATCOCode', '').strip()
        if not NET_PLATFORM.fullmatch(code) or r.get('Status', '').lower() in ('del', 'inactive'):
            continue
        if r.get('StopType') and r['StopType'] != 'PLT':
            continue
        try:
            lat, lon = float(r['Latitude']), float(r['Longitude'])
        except (KeyError, ValueError, TypeError):
            continue
        name = re.sub(r'\s+Tram Stop$', '', r.get('CommonName', ''), flags=re.I).strip()
        if not name:
            continue
        g = groups.setdefault(name, {'name': name, 'lat': 0., 'lon': 0., 'platforms': []})
        g['lat'] += lat
        g['lon'] += lon
        g['platforms'].append({'id': code, 'label': platform_label(code, r.get('Indicator', ''), r.get('Bearing', ''))})
    for g in groups.values():
        n = len(g['platforms'])
        g['lat'] /= n
        g['lon'] /= n
    if len(groups) < 35:
        raise BuildError(f'Only {len(groups)} NET stops identified; check NaPTAN CSV format and coverage')
    return sorted(groups.values(), key=lambda g: g['name'])


# ---------------------------------------------------------------- special days

def load_special_days(path=ROOT / 'special-days.json'):
    """{date: (use_date or None, notice or None)} from special-days.json."""
    raw = json.loads(Path(path).read_text())
    days = raw.get('days', raw)
    out = {}
    for d, v in days.items():
        if d.startswith('_'):
            continue
        date.fromisoformat(d)
        if isinstance(v, dict):
            use, notice = v.get('use'), v.get('notice')
        else:
            use, notice = v, None
        if use is not None:
            date.fromisoformat(use)
        out[d] = (use, notice or ('No trams run today.' if use is None else None))
    return out


# ---------------------------------------------------------------- bank holidays

SCOTLAND_ONLY = {'Jan2ndScotland', 'Jan2ndScotlandHoliday', 'StAndrewsDay', 'StAndrewsDayHoliday',
                 'AugustBankHolidayScotland'}


def bank_holiday_sets(govuk_json, years):
    """TransXChange bank holiday names -> set of dates, for England and Wales."""
    events = [(e['title'], date.fromisoformat(e['date'])) for e in govuk_json['england-and-wales']['events']]
    titled = lambda *keys: {d for t, d in events if any(k in t.lower() for k in keys)}
    fixed = lambda m, dd: {date(y, m, dd) for y in years}
    s = {
        'ChristmasDay': fixed(12, 25), 'BoxingDay': fixed(12, 26), 'NewYearsDay': fixed(1, 1),
        'ChristmasEve': fixed(12, 24), 'NewYearsEve': fixed(12, 31),
        'ChristmasDayHoliday': {d for d in titled('christmas') if (d.month, d.day) != (12, 25)},
        'BoxingDayHoliday': {d for d in titled('boxing') if (d.month, d.day) != (12, 26)},
        'NewYearsDayHoliday': {d for d in titled('new year') if (d.month, d.day) != (1, 1)},
        'GoodFriday': titled('good friday'), 'EasterMonday': titled('easter monday'),
        'MayDay': titled('early may'), 'SpringBank': titled('spring bank'),
        'LateSummerBankHolidayNotScotland': titled('summer bank'),
    }
    s['Christmas'] = s['ChristmasDay'] | s['BoxingDay']
    s['DisplacementHolidays'] = s['ChristmasDayHoliday'] | s['BoxingDayHoliday'] | s['NewYearsDayHoliday']
    s['EarlyRunOff'] = s['EarlyRunOffDays'] = s['ChristmasEve'] | s['NewYearsEve']
    s['HolidayMondays'] = (s['EasterMonday'] | s['MayDay'] | s['SpringBank'] | s['LateSummerBankHolidayNotScotland']
                           | {d for d in s['DisplacementHolidays'] if d.weekday() == 0})
    s['AllBankHolidays'] = {d for _, d in events} | s['ChristmasDay'] | s['BoxingDay'] | s['NewYearsDay']
    s['AllHolidaysExceptChristmas'] = s['AllBankHolidays'] - s['Christmas'] - s['ChristmasDayHoliday'] - s['BoxingDayHoliday']
    for name in SCOTLAND_ONLY:
        s[name] = set()
    return s


# ---------------------------------------------------------------- TransXChange

WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
DAY_GROUPS = {'MondayToFriday': {0, 1, 2, 3, 4}, 'MondayToSaturday': {0, 1, 2, 3, 4, 5},
              'MondayToSunday': set(range(7)), 'Weekend': {5, 6}}
DAY_GROUPS.update({d: {i} for i, d in enumerate(WEEKDAYS)})
DAY_GROUPS.update({'Not' + d: set(range(7)) - {i} for i, d in enumerate(WEEKDAYS)})


def seconds(duration):
    """ISO 8601 duration such as PT1M30S -> seconds."""
    if not duration:
        return 0
    m = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?', duration.strip())
    if not m:
        raise BuildError(f'Unrecognised duration {duration!r}')
    d, h, mi, s = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + int(float(s or 0))


def text(el, path, default=None):
    found = el.find(path) if el is not None else None
    return found.text.strip() if found is not None and found.text else default


def strip_namespaces(root):
    for el in root.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return root


def date_ranges(el):
    return [(date.fromisoformat(text(r, 'StartDate')), date.fromisoformat(text(r, 'EndDate', text(r, 'StartDate'))))
            for r in (el.findall('DateRange') if el is not None else [])]


def holiday_names(el):
    names = set()
    if el is None:
        return names
    for child in el:
        if child.tag == 'OtherPublicHoliday':
            names.add('date:' + text(child, 'Date'))
        else:
            names.add(child.tag)
    return names


def parse_profile(el):
    """OperatingProfile element -> dict, or None if absent."""
    if el is None:
        return None
    if el.find('ServicedOrganisationDayType') is not None:
        print('Warning: ServicedOrganisationDayType ignored', file=sys.stderr)
    regular = el.find('RegularDayType')
    days, holidays_only = set(DAY_GROUPS['MondayToFriday']), False
    if regular is not None:
        if regular.find('HolidaysOnly') is not None:
            days, holidays_only = set(), True
        dow = regular.find('DaysOfWeek')
        if dow is not None:
            days = set()
            for child in dow:
                if child.tag not in DAY_GROUPS:
                    raise BuildError(f'Unrecognised DaysOfWeek value {child.tag}')
                days |= DAY_GROUPS[child.tag]
    special, bank = el.find('SpecialDaysOperation'), el.find('BankHolidayOperation')
    return {'days': days, 'holidays_only': holidays_only,
            'special_op': date_ranges(special.find('DaysOfOperation') if special is not None else None),
            'special_nonop': date_ranges(special.find('DaysOfNonOperation') if special is not None else None),
            'bh_op': holiday_names(bank.find('DaysOfOperation') if bank is not None else None),
            'bh_nonop': holiday_names(bank.find('DaysOfNonOperation') if bank is not None else None)}


def holiday_dates(names, holidays):
    out = set()
    for n in names:
        if n.startswith('date:'):
            out.add(date.fromisoformat(n[5:]))
        elif n in holidays:
            out |= holidays[n]
        else:
            raise BuildError(f'Unrecognised bank holiday name {n}')
    return out


def runs_on(profile, day, holidays):
    """Whether a journey with this operating profile runs on this date."""
    if any(s <= day <= e for s, e in profile['special_nonop']):
        return False
    if any(s <= day <= e for s, e in profile['special_op']):
        return True
    if day in holiday_dates(profile['bh_nonop'], holidays):
        return False
    if day in holiday_dates(profile['bh_op'], holidays):
        return True
    if profile['holidays_only']:
        return False
    return day.weekday() in profile['days']


def clean_name(name):
    return re.sub(r'\s+(Tram Stop|Tram Station)$', '', (name or '').strip(), flags=re.I).strip()


def parse_txc(xml_bytes, source=''):
    """Services in one TransXChange document that call at NET platforms.

    Returns a list of services: {code, start, end, revision, modified, source, journeys},
    each journey {profile, stops: [(platform, seconds after midnight of its service day, destination)]}.
    """
    root = strip_namespaces(ET.fromstring(xml_bytes))
    revision = int(root.get('RevisionNumber') or 0)
    modified = root.get('ModificationDateTime') or root.get('CreationDateTime') or ''
    names = {text(s, 'StopPointRef'): clean_name(text(s, 'CommonName'))
             for s in root.iterfind('StopPoints/AnnotatedStopPointRef')}
    links = {}
    for section in root.iterfind('JourneyPatternSections/JourneyPatternSection'):
        for link in section.iterfind('JourneyPatternTimingLink'):
            f, t = link.find('From'), link.find('To')
            links[link.get('id')] = {
                'from': text(f, 'StopPointRef'), 'to': text(t, 'StopPointRef'),
                'from_activity': text(f, 'Activity', 'pickUpAndSetDown'),
                'from_wait': seconds(text(f, 'WaitTime')), 'to_wait': seconds(text(t, 'WaitTime')),
                'from_destination': text(f, 'DynamicDestinationDisplay'),
                'run': seconds(text(link, 'RunTime'))}
    section_links = {s.get('id'): [l.get('id') for l in s.iterfind('JourneyPatternTimingLink')]
                     for s in root.iterfind('JourneyPatternSections/JourneyPatternSection')}
    services = []
    for service in root.iterfind('Services/Service'):
        code = text(service, 'ServiceCode')
        period = service.find('OperatingPeriod')
        start = date.fromisoformat(text(period, 'StartDate'))
        end_text = text(period, 'EndDate')
        end = date.fromisoformat(end_text) if end_text else date(9999, 12, 31)
        default_profile = parse_profile(service.find('OperatingProfile')) or parse_profile(ET.Element('OperatingProfile'))
        patterns = {}
        for jp in service.iterfind('StandardService/JourneyPattern'):
            ids = [lid for ref in jp.iterfind('JourneyPatternSectionRefs') for lid in section_links.get(ref.text.strip(), [])]
            patterns[jp.get('id')] = {'links': ids, 'destination': text(jp, 'DestinationDisplay'),
                                      'profile': parse_profile(jp.find('OperatingProfile'))}
        services.append({'code': code, 'start': start, 'end': end, 'revision': revision, 'modified': modified,
                         'source': source, 'journeys': [], 'patterns': patterns, 'default_profile': default_profile})
    by_code = {s['code']: s for s in services}
    vjs = {vj.get('VehicleJourneyCode') or text(vj, 'VehicleJourneyCode'): vj for vj in root.iterfind('VehicleJourneys/VehicleJourney')}
    for vj in root.iterfind('VehicleJourneys/VehicleJourney'):
        service = by_code.get(text(vj, 'ServiceRef'))
        if service is None:
            continue
        base = vjs.get(text(vj, 'VehicleJourneyRef')) if vj.find('JourneyPatternRef') is None else None
        jp_ref = text(vj, 'JourneyPatternRef') or text(base, 'JourneyPatternRef')
        pattern = service['patterns'].get(jp_ref)
        if pattern is None:
            raise BuildError(f'{source}: journey pattern {jp_ref} not found')
        profile = (parse_profile(vj.find('OperatingProfile')) or (base is not None and parse_profile(base.find('OperatingProfile')))
                   or pattern['profile'] or service['default_profile'])
        h, m, *s = map(int, text(vj, 'DepartureTime').split(':'))
        t = h * 3600 + m * 60 + (s[0] if s else 0) + 86400 * int(text(vj, 'DepartureDayShift', '0'))
        overrides = {}
        for vl in vj.iterfind('VehicleJourneyTimingLink'):
            o = {}
            if vl.find('RunTime') is not None:
                o['run'] = seconds(text(vl, 'RunTime'))
            if vl.find('From/WaitTime') is not None:
                o['from_wait'] = seconds(text(vl, 'From/WaitTime'))
            if vl.find('To/WaitTime') is not None:
                o['to_wait'] = seconds(text(vl, 'To/WaitTime'))
            overrides[text(vl, 'JourneyPatternTimingLinkRef')] = o
        steps = [{**links[lid], **overrides.get(lid, {})} for lid in pattern['links']]
        if not steps:
            continue
        destination = clean_name(text(vj, 'DestinationDisplay') or pattern['destination'] or names.get(steps[-1]['to']))
        calls = []
        for step in steps:
            t += step['from_wait']
            if step['from_activity'] in ('pickUp', 'pickUpAndSetDown') and NET_PLATFORM.fullmatch(step['from'] or ''):
                calls.append((step['from'], t, clean_name(step['from_destination']) or destination))
            t += step['run'] + step['to_wait']
        service['journeys'].append({'profile': profile, 'stops': calls})
    for s in services:
        del s['patterns'], s['default_profile']
    return [s for s in services if any(j['stops'] for j in s['journeys'])]


def departures_on(day, services, holidays):
    """{platform: [(minutes after midnight, destination)]} for one service day.

    Where several files hold the same service for this date (TNDS revisions), use the
    one whose operating period starts latest, then the highest revision, then the newest.
    """
    chosen = {}
    for s in services:
        if s['start'] <= day <= s['end']:
            key = (s['start'], s['revision'], s['modified'])
            if s['code'] not in chosen or key > chosen[s['code']][0]:
                chosen[s['code']] = (key, s)
    out = {}
    for _, s in chosen.values():
        for j in s['journeys']:
            if runs_on(j['profile'], day, holidays):
                for platform, t, dest in j['stops']:
                    out.setdefault(platform, set()).add((t // 60, dest))
    return {p: sorted(v) for p, v in out.items()}


# ---------------------------------------------------------------- TNDS download

def tnds_documents():
    """Yield (name, xml bytes) for TransXChange files that mention NET platforms."""
    match = re.compile(os.environ['TNDS_MATCH']) if os.environ.get('TNDS_MATCH') else None
    local = os.environ.get('TNDS_FILE')
    if local:
        path = Path(local)
        if path.is_dir():
            for f in sorted(path.rglob('*.xml')):
                data = f.read_bytes()
                if b'9400ZZNO' in data:
                    yield f.name, data
            return
        if path.suffix.lower() == '.xml':
            yield path.name, path.read_bytes()
            return
        yield from zip_documents(path, match)
        return
    user, password = os.environ.get('TNDS_USER'), os.environ.get('TNDS_PASS')
    if not (user and password):
        raise BuildError('No timetable source: set TNDS_USER and TNDS_PASS (or TNDS_FILE for a local copy)')
    region = os.environ.get('TNDS_REGION', 'EM.zip')
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / region
        with ftplib.FTP(TNDS_HOST, timeout=120) as ftp:
            ftp.login(user, password)
            ftp.cwd(TNDS_DIR)
            available = sorted(name for name, _ in ftp.mlsd() if name.endswith('.zip'))
            if region not in available:
                raise BuildError(f'{region} not on the TNDS server; available: {", ".join(available)}')
            stamp = ftp.voidcmd('MDTM ' + region).split()[-1]
            TNDS_INFO.update(file=region, modified=f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}')
            with open(target, 'wb') as fh:
                ftp.retrbinary('RETR ' + region, fh.write)
        yield from zip_documents(target, match)


TNDS_INFO = {}


def zip_documents(path, match):
    with zipfile.ZipFile(path) as z:
        if 'modified' not in TNDS_INFO:
            newest = max((datetime(*i.date_time[:3]) for i in z.infolist()), default=None)
            TNDS_INFO.update(file=Path(path).name, modified=newest.date().isoformat() if newest else None)
        for info in z.infolist():
            if info.is_dir() or not info.filename.lower().endswith('.xml'):
                continue
            if match and not match.search(info.filename):
                continue
            data = z.read(info)
            if b'9400ZZNO' in data:
                yield info.filename, data


# ---------------------------------------------------------------- bustimes.org (interim)

def bustimes_slugs():
    """NET's service page names on bustimes.org, found from a city-centre stop's page."""
    html = get(BUSTIMES + '/stops/9400ZZNOOMS1').decode('utf-8', 'replace')
    slugs = sorted(set(re.findall(r'href="/services/([a-z0-9-]+)"', html)))
    if not slugs:
        raise BuildError('No NET service found on bustimes.org')
    return slugs


def parse_bustimes_cell(td, day):
    """(minutes, passengers can board) for one timetable cell, or None if empty.

    Footnote marks are <abbr> elements: "set down only" means no boarding there;
    "pick up only" still allows boarding. Any other mark fails the build.
    """
    boarding = True
    for abbr in td.find_all('abbr'):
        meaning = abbr.get('title', '').strip().lower()
        if meaning == 'set down only':
            boarding = False
        elif meaning != 'pick up only':
            raise BuildError(f'{day}: unknown timetable mark {abbr.get_text(strip=True)!r} ({meaning!r})')
        abbr.extract()
    value = td.get_text('', strip=True)
    if not value:
        return None
    m = re.fullmatch(r'(\d\d):(\d\d)(⁺¹)?', value)
    if not m:
        raise BuildError(f'{day}: unexpected timetable cell {value!r}')
    return int(m.group(1)) * 60 + int(m.group(2)) + (1440 if m.group(3) else 0), boarding


def parse_bustimes_grid(html, day, names):
    """{platform: {(minutes, destination)}} from a bustimes.org service timetable page.

    Each table is one direction: a row per platform, a column per tram. Times marked
    with a superscript 1 are after midnight. A tram that starts before 03:00 without
    that mark belongs to the previous day, whose page lists it with the mark, so it is
    skipped here. A tram's last call is its destination and is not a departure.
    """
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    select = soup.find('select', attrs={'name': 'date'})
    chosen = select.find('option', selected=True) if select else None
    if chosen is None or chosen.get('value') != day.isoformat():
        raise BuildError(f'bustimes.org did not return the timetable for {day}')
    tables = soup.find_all('table', class_='timetable')
    if not tables:
        raise BuildError(f'No timetable tables on bustimes.org for {day}')
    out = {}
    for table in tables:
        rows = []
        for tr in table.find_all('tr'):
            th = tr.find('th')
            link = th.find('a', href=True) if th else None
            m = re.search(r'/stops/(9400ZZNO[A-Z0-9]+)', link['href']) if link else None
            if not m:
                raise BuildError(f'{day}: unexpected timetable row {tr.get_text(" ", strip=True)[:60]!r}')
            rows.append((m.group(1), tr.find_all('td')))
        widths = {len(cells) for _, cells in rows}
        if len(widths) != 1:
            raise BuildError(f'{day}: timetable rows have different lengths {sorted(widths)}')
        for col in range(widths.pop()):
            calls = []
            for code, cells in rows:
                cell = parse_bustimes_cell(cells[col], day)
                if cell:
                    calls.append((cell[0], code, cell[1]))
            if len(calls) < 2 or calls[0][0] < 180:
                continue
            if any(b[0] < a[0] for a, b in zip(calls, calls[1:])):
                raise BuildError(f'{day}: times go backwards along a tram\'s route at {calls[0][1]} {hhmm(calls[0][0])}')
            destination = names.get(calls[-1][1], calls[-1][1])
            for t, code, boarding in calls[:-1]:
                if boarding:
                    out.setdefault(code, set()).add((t, destination))
    return out


def bustimes_departures(days, names):
    """{date: {platform: [(minutes, destination)]}} for each date, one page per service per date."""
    slugs = bustimes_slugs()
    out = {}
    for day in sorted(days):
        merged = {}
        for slug in slugs:
            time.sleep(2)
            html = get(f'{BUSTIMES}/services/{slug}?date={day.isoformat()}').decode('utf-8', 'replace')
            for code, deps in parse_bustimes_grid(html, day, names).items():
                merged.setdefault(code, set()).update(deps)
        out[day] = {p: sorted(v) for p, v in merged.items()}
    print(f'Read {len(days)} days of NET timetable from bustimes.org ({", ".join(slugs)})')
    return out


# ---------------------------------------------------------------- build

def hhmm(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def effective_date(day, special):
    """The date whose timetable to use for this day, or None for no trams, and its notice."""
    use, notice = special.get(day.isoformat(), (day.isoformat(), None))
    return (None if use is None else date.fromisoformat(use)), notice


def day_file(day, departures_for, special, platform_ids):
    """The JSON for one service date, with special days applied."""
    use, notice = effective_date(day, special)
    deps = {} if use is None else departures_for(use)
    destinations = sorted({d for v in deps.values() for _, d in v})
    index = {d: i for i, d in enumerate(destinations)}
    return {'date': day.isoformat(), 'notice': notice, 'destinations': destinations,
            'platforms': {p: [[hhmm(m), index[d]] for m, d in deps[p]] for p in sorted(deps) if p in platform_ids}}


def frequency_groups(stops):
    """(label, platform ids) pairs for the frequency check: one per line end, else one per platform."""
    groups = []
    for s in stops:
        ids = sorted(p['id'] for p in s['platforms'])
        groups += [(s['name'], ids)] if s['name'] in TERMINI else [(i, [i]) for i in ids]
    return groups


def check_build(stops, files, special):
    """Raise BuildError listing every failed check."""
    problems = []
    platform_ids = {p['id'] for s in stops for p in s['platforms']}
    if len(stops) < 35:
        problems.append(f'only {len(stops)} stops (need 35)')
    if len(platform_ids) < 90:
        problems.append(f'only {len(platform_ids)} active platforms (need 90)')
    for f in files:
        day = date.fromisoformat(f['date'])
        rule = special.get(f['date'])
        if rule and rule[0] is None and f['platforms']:
            problems.append(f'{f["date"]} is marked as no trams but has departures')
        unknown = set(f['destinations']) - KNOWN_DESTINATIONS
        if unknown:
            problems.append(f'{f["date"]}: unexpected destinations {sorted(unknown)}')
        if day.weekday() == 6 or rule:  # Sundays, and special days (no trams, or another day's times)
            continue
        span = f'{hhmm(CHECK_FROM)}-{hhmm(CHECK_TO)}'
        for label, ids in frequency_groups(stops):
            times = [int(t[:2]) * 60 + int(t[3:]) for p in ids for t, _ in f['platforms'].get(p, [])]
            day_times = sorted(t for t in times if CHECK_FROM <= t <= CHECK_TO)
            if not day_times:
                problems.append(f'{f["date"]} {label}: no departures {span}')
                continue
            points = [CHECK_FROM] + day_times + [CHECK_TO]
            gap, at = max((b - a, a) for a, b in zip(points, points[1:]))
            if gap > MAX_GAP:
                problems.append(f'{f["date"]} {label}: gap of {gap} min from {hhmm(at)} ({span})')
    if problems:
        shown = problems[:40] + ([f'... and {len(problems) - 40} more'] if len(problems) > 40 else [])
        raise BuildError('Build checks failed:\n  ' + '\n  '.join(shown))


def build(today=None, out=OUT):
    today = today or datetime.now(UK).date()
    csv_file = ROOT / 'stops.csv'
    stops = parse_stops(csv_file.read_bytes() if csv_file.exists() else get(NAPTAN))
    platform_ids = {p['id'] for s in stops for p in s['platforms']}
    special = load_special_days()
    # Yesterday too: just after midnight the page reads it for trams still running from the day before.
    days = [today + timedelta(days=i) for i in range(-1, DAYS)]
    if os.environ.get('TNDS_FILE') or os.environ.get('TNDS_USER'):
        source = 'Traveline National Dataset'
        holidays = bank_holiday_sets(json.loads(get(BANK_HOLIDAYS)), range(today.year - 1, today.year + 3))
        services, sources = [], []
        for name, data in tnds_documents():
            found = parse_txc(data, name)
            if found:
                services += found
                sources.append(name)
        if not services:
            raise BuildError('No NET services found in the timetable data')
        print(f'Read {len(services)} NET service versions from {len(sources)} files: {", ".join(sources[:10])}')
        departures_for = lambda d: departures_on(d, services, holidays)
    else:
        source = 'bustimes.org (Traveline National Dataset)'
        names = {p['id']: s['name'] for s in stops for p in s['platforms']}
        needed = {u for u in (effective_date(d, special)[0] for d in days) if u is not None}
        timetable = bustimes_departures(needed, names)
        departures_for = timetable.__getitem__
    files = [day_file(d, departures_for, special, platform_ids) for d in days]
    check_build(stops, files, special)

    if out.exists():
        shutil.rmtree(out)
    (out / 'data' / 'departures').mkdir(parents=True)
    write = lambda path, obj: (out / path).write_text(json.dumps(obj, separators=(',', ':'), ensure_ascii=False))
    write('data/stops.json', {'stops': stops})
    for f in files:
        write(f'data/departures/{f["date"]}.json', f)
    built = datetime.now(timezone.utc).isoformat(timespec='seconds')
    write('data/meta.json', {'built_at': built, 'source': source, 'tnds': TNDS_INFO, 'first': files[0]['date'], 'last': files[-1]['date']})
    page = (ROOT / 'index.html').read_text()
    if source.startswith('bustimes.org'):
        credit = '>Timetable: Traveline National Dataset</a>'
        if page.count(credit) != 1:
            raise BuildError('Could not find the timetable credit in index.html to add bustimes.org')
        page = page.replace(credit, credit + ', via <a href="https://bustimes.org/" target="_blank" rel="noopener">bustimes.org</a>')
    (out / 'index.html').write_text(page)
    (out / 'sw.js').write_text((ROOT / 'sw.js').read_text().replace("'nexttram-__VERSION__'", f"'nexttram-{built}'"))
    print(f'Wrote {len(stops)} stops, {len(platform_ids)} platforms, {len(files)} days from {files[0]["date"]} to {files[-1]["date"]}')


if __name__ == '__main__':
    try:
        build()
    except BuildError as e:
        sys.exit(f'BUILD FAILED: {e}')
