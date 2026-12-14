"""Tests for build.py using small synthetic TransXChange files (not real NET data).

Run with: python -m unittest discover -s tests
"""
import json, sys, tempfile, unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402

GOVUK = {'england-and-wales': {'events': [
    {'title': 'Christmas Day', 'date': '2026-12-25'},
    {'title': 'Boxing Day', 'date': '2026-12-28'},
    {'title': 'New Year’s Day', 'date': '2027-01-01'}]}}
HOLIDAYS = build.bank_holiday_sets(GOVUK, range(2026, 2028))

A, B, C = '9400ZZNOAAA1', '9400ZZNOBBB1', '9400ZZNOCCC1'


def txc(start='2026-11-30', revision=1, journeys='', end='2027-01-31'):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<TransXChange xmlns="http://www.transxchange.org.uk/" RevisionNumber="{revision}" ModificationDateTime="2026-12-11T00:00:00">
 <StopPoints>
  <AnnotatedStopPointRef><StopPointRef>{A}</StopPointRef><CommonName>Alpha Tram Stop</CommonName></AnnotatedStopPointRef>
  <AnnotatedStopPointRef><StopPointRef>{B}</StopPointRef><CommonName>Beta Tram Stop</CommonName></AnnotatedStopPointRef>
  <AnnotatedStopPointRef><StopPointRef>{C}</StopPointRef><CommonName>Hucknall Tram Stop</CommonName></AnnotatedStopPointRef>
 </StopPoints>
 <JourneyPatternSections>
  <JourneyPatternSection id="S1">
   <JourneyPatternTimingLink id="L1"><From SequenceNumber="1"><StopPointRef>{A}</StopPointRef></From>
    <To SequenceNumber="2"><StopPointRef>{B}</StopPointRef><WaitTime>PT30S</WaitTime></To><RunTime>PT2M</RunTime></JourneyPatternTimingLink>
   <JourneyPatternTimingLink id="L2"><From SequenceNumber="2"><StopPointRef>{B}</StopPointRef></From>
    <To SequenceNumber="3"><StopPointRef>{C}</StopPointRef></To><RunTime>PT3M</RunTime></JourneyPatternTimingLink>
  </JourneyPatternSection>
 </JourneyPatternSections>
 <Services><Service><ServiceCode>NET1</ServiceCode>
  <OperatingPeriod><StartDate>{start}</StartDate><EndDate>{end}</EndDate></OperatingPeriod>
  <StandardService><JourneyPattern id="JP1"><JourneyPatternSectionRefs>S1</JourneyPatternSectionRefs></JourneyPattern></StandardService>
 </Service></Services>
 <VehicleJourneys>{journeys}</VehicleJourneys>
</TransXChange>'''.encode()


def vj(code, time, profile, extra=''):
    return (f'<VehicleJourney><OperatingProfile>{profile}</OperatingProfile><VehicleJourneyCode>{code}</VehicleJourneyCode>'
            f'<ServiceRef>NET1</ServiceRef><LineRef>L</LineRef><JourneyPatternRef>JP1</JourneyPatternRef>'
            f'<DepartureTime>{time}</DepartureTime>{extra}</VehicleJourney>')


MON_SAT = ('<RegularDayType><DaysOfWeek><MondayToSaturday/></DaysOfWeek></RegularDayType>'
           '<BankHolidayOperation><DaysOfNonOperation><AllBankHolidays/></DaysOfNonOperation></BankHolidayOperation>')
SUNDAY = ('<RegularDayType><DaysOfWeek><Sunday/></DaysOfWeek></RegularDayType>'
          '<BankHolidayOperation><DaysOfOperation><AllBankHolidays/></DaysOfOperation></BankHolidayOperation>')
NOT_XMAS_EVE = ('<RegularDayType><DaysOfWeek><MondayToFriday/></DaysOfWeek></RegularDayType>'
                '<SpecialDaysOperation><DaysOfNonOperation><DateRange><StartDate>2026-12-24</StartDate>'
                '<EndDate>2026-12-24</EndDate></DateRange></DaysOfNonOperation></SpecialDaysOperation>')

JOURNEYS = ''.join([
    vj('late', '23:55:00', MON_SAT),
    vj('sun', '10:00:00', SUNDAY),
    vj('shift', '00:10:00', MON_SAT, '<DepartureDayShift>1</DepartureDayShift>'),
    vj('weekday', '08:00:00', NOT_XMAS_EVE),
    vj('slow', '09:00:00', MON_SAT, '<VehicleJourneyTimingLink><JourneyPatternTimingLinkRef>L1</JourneyPatternTimingLinkRef>'
                                    '<RunTime>PT5M</RunTime></VehicleJourneyTimingLink>'),
])


def deps(day, services):
    return build.departures_on(date.fromisoformat(day), services, HOLIDAYS)


class TxcTests(unittest.TestCase):
    def setUp(self):
        self.services = build.parse_txc(txc(journeys=JOURNEYS), 'test.xml')

    def test_ordinary_monday(self):
        d = deps('2026-12-21', self.services)
        self.assertEqual(d[A], [(8 * 60, 'Hucknall'), (9 * 60, 'Hucknall'), (23 * 60 + 55, 'Hucknall'), (24 * 60 + 10, 'Hucknall')])
        # 2 min run plus 30 s wait at B, truncated to the minute; the slow journey takes 5 min
        self.assertEqual(d[B], [(8 * 60 + 2, 'Hucknall'), (9 * 60 + 5, 'Hucknall'), (23 * 60 + 57, 'Hucknall'), (24 * 60 + 12, 'Hucknall')])
        self.assertNotIn(C, d, 'the terminus has no departures')

    def test_sunday_and_boxing_day_substitute(self):
        self.assertEqual(deps('2026-12-27', self.services)[A], [(600, 'Hucknall')])
        # 28 Dec 2026 is the Boxing Day bank holiday: Mon-Sat journeys stop and Sunday ones run.
        # The 08:00 journey has no bank holiday rule, so it runs as on any Monday.
        self.assertEqual(deps('2026-12-28', self.services)[A], [(480, 'Hucknall'), (600, 'Hucknall')])
        # 26 Dec 2026 is a Saturday and Boxing Day itself, also a bank holiday
        self.assertEqual(deps('2026-12-26', self.services)[A], [(600, 'Hucknall')])

    def test_special_day_of_non_operation(self):
        times = [t for t, _ in deps('2026-12-24', self.services)[A]]
        self.assertNotIn(480, times)
        self.assertIn(540, times)

    def test_outside_operating_period(self):
        self.assertEqual(deps('2027-02-01', self.services), {})

    def test_later_revision_replaces_earlier(self):
        newer = build.parse_txc(txc(start='2026-12-23', revision=2, journeys=vj('new', '12:00:00', MON_SAT)), 'new.xml')
        both = self.services + newer
        self.assertEqual(deps('2026-12-22', both)[A][0][0], 480)
        self.assertEqual(deps('2026-12-23', both)[A], [(720, 'Hucknall')])

    def test_unknown_holiday_name_fails(self):
        bad = MON_SAT.replace('AllBankHolidays', 'MadeUpDay')
        services = build.parse_txc(txc(journeys=vj('x', '08:00:00', bad)), 'bad.xml')
        with self.assertRaises(build.BuildError):
            deps('2026-12-21', services)

    def test_durations(self):
        self.assertEqual(build.seconds('PT1M30S'), 90)
        self.assertEqual(build.seconds('PT2H'), 7200)
        self.assertEqual(build.seconds(None), 0)


class DayFileTests(unittest.TestCase):
    def setUp(self):
        self.services = build.parse_txc(txc(journeys=JOURNEYS), 'test.xml')
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / 'special.json').write_text(json.dumps({'days': {
            '2026-12-25': None, '2026-12-29': {'use': '2026-12-27', 'notice': 'Sunday service.'}}}))
        self.special = build.load_special_days(self.tmp / 'special.json')

    def file(self, day):
        return build.day_file(date.fromisoformat(day), lambda d: build.departures_on(d, self.services, HOLIDAYS), self.special, {A, B})

    def test_shape_and_after_midnight_times(self):
        f = self.file('2026-12-21')
        self.assertEqual(f['destinations'], ['Hucknall'])
        self.assertEqual(f['platforms'][A], [['08:00', 0], ['09:00', 0], ['23:55', 0], ['24:10', 0]])
        self.assertIsNone(f['notice'])

    def test_no_trams_and_substitute_days(self):
        self.assertEqual(self.file('2026-12-25')['platforms'], {})
        self.assertEqual(self.file('2026-12-25')['notice'], 'No trams run today.')
        f = self.file('2026-12-29')
        self.assertEqual(f['platforms'][A], [['10:00', 0]])
        self.assertEqual(f['notice'], 'Sunday service.')


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.stops = [{'name': f'S{i}', 'lat': 0, 'lon': 0, 'platforms': [{'id': f'9400ZZNOS{i:02d}1'}, {'id': f'9400ZZNOS{i:02d}2'},
                                                                         {'id': f'9400ZZNOS{i:02d}3'}]} for i in range(35)]
        ids = [p['id'] for s in self.stops for p in s['platforms']]
        every10 = [[build.hhmm(t), 0] for t in range(6 * 60, 23 * 60, 10)]
        self.good = {'date': '2026-12-21', 'notice': None, 'destinations': ['Hucknall'], 'platforms': {p: every10 for p in ids}}

    def test_good_day_passes(self):
        build.check_build(self.stops, [self.good], {})

    def test_gap_fails(self):
        bad = json.loads(json.dumps(self.good))
        first = next(iter(bad['platforms']))
        bad['platforms'][first] = [t for t in bad['platforms'][first] if not '12:00' <= t[0] <= '12:30']
        with self.assertRaisesRegex(build.BuildError, 'gap of 50 min'):
            build.check_build(self.stops, [bad], {})

    def test_line_end_platforms_count_together(self):
        stops = self.stops + [{'name': 'Hucknall', 'lat': 0, 'lon': 0, 'platforms': [{'id': '9400ZZNOHKL1'}, {'id': '9400ZZNOHKL2'}]}]
        times = [build.hhmm(t) for t in range(6 * 60, 23 * 60, 10)]
        day = json.loads(json.dumps(self.good))
        day['platforms']['9400ZZNOHKL1'] = [[t, 0] for t in times[0::2]]
        day['platforms']['9400ZZNOHKL2'] = [[t, 0] for t in times[1::2]]
        build.check_build(stops, [day], {})
        day['platforms']['9400ZZNOHKL2'] = []
        with self.assertRaisesRegex(build.BuildError, 'Hucknall: gap of 20 min'):
            build.check_build(stops, [day], {})

    def test_unknown_destination_fails(self):
        bad = {**self.good, 'destinations': ['Atlantis']}
        with self.assertRaisesRegex(build.BuildError, 'Atlantis'):
            build.check_build(self.stops, [bad], {})

    def test_departures_on_no_tram_day_fail(self):
        with self.assertRaisesRegex(build.BuildError, 'no trams'):
            build.check_build(self.stops, [{**self.good, 'date': '2026-12-25'}], {'2026-12-25': (None, 'x')})


if __name__ == '__main__':
    unittest.main()
