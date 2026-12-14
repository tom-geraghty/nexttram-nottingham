# NextTram Nottingham

Find nearby Nottingham tram stops, see the next scheduled trams, and how long you have to walk there. A static site: the timetable is turned into small JSON files at build time, and the page works out the next trams itself from the phone's clock. Nothing about your location or the stops you look at leaves your phone.

> **Status (14 Dec 2026): until there's a TNDS login, the build reads NET's timetable from bustimes.org, once per build.** bustimes.org publishes the same TNDS data, one page per day for the whole line (about 18 pages a build, two seconds apart). Once `TNDS_USER` and `TNDS_PASS` are set on Render, the build reads TNDS directly instead; that reader is tested only on made-up files so far (see "Checking it against reality"). Live at https://nexttram-static.onrender.com (Render static site `nexttram-static`). The older Python web service (`nexttram-nottingham`) is suspended on Render.

## How it works

`build.py` (Python 3.10+; BeautifulSoup for the bustimes.org source) runs on every deploy and writes `public/`:

- **Stops:** downloads NaPTAN's area 940 CSV, keeps active NET platforms (`9400ZZNO…`), groups them by stop name, and writes `data/stops.json`. Each platform gets a fallback label from its direction of travel ("North-east bound") or platform number; the page replaces it with "Towards X or Y" from the next departures.
- **Timetable, interim source (no TNDS login set):** reads bustimes.org's whole-line timetable page for each date needed (`/services/tram-…?date=YYYY-MM-DD`). Each page has one table per direction, a row per platform and a column per tram. A tram's destination is the last stop it calls at; times marked "set down only" (no boarding) are dropped, and any other unexpected mark fails the build. Each page also lists the previous evening's trams that run past midnight; those are skipped, since they belong to the day before.
- **Timetable, TNDS (with `TNDS_USER` and `TNDS_PASS`, or `TNDS_FILE`):** reads NET's TransXChange files from the Traveline National Dataset (TNDS) and works out the departure time at every NET platform for each journey, with its destination and the days it runs (days of the week, bank holidays, special days of operation and non-operation, and the service's date range). Bank holiday dates come from gov.uk.
- **Day files:** one `data/departures/YYYY-MM-DD.json` for yesterday and each of the next 21 days, with times per platform and destinations as indices. A journey that runs past midnight belongs to the day it started, written as 24:xx. `data/meta.json` records when it was built, the source, the TNDS file date and the dates covered. The page footer credits bustimes.org when it was the source.
- **Special days:** `special-days.json` holds NET's published arrangements where the data is wrong or needs a note (for Christmas 2026: no trams on 25 Dec; Sunday service on 26 Dec, 28 Dec and 1 Jan, using a nearby Sunday's times). Each date maps to `null` (no trams), a date whose times to use, or `{"use": ..., "notice": ...}`. **Check it against NET's announcements every year.**
- **Checks:** the build fails, leaving the previous deploy live, if:
  - there are fewer than 35 stops or 90 platforms;
  - on a Monday to Saturday that isn't a special day, any platform has a gap of more than 15 minutes between 08:00 and 21:00. A line end's two platforms count as one, because trams use either. The check starts at 08:00 rather than 07:00 because trams are still building up to every 10 minutes until about 07:30 (gaps of up to 18 minutes on Saturdays);
  - a no-trams day has departures;
  - a destination isn't in `KNOWN_DESTINATIONS` in `build.py`: the four line ends plus three short workings seen in the data (Shipstone Street, Nottingham Station and Wilkinson Street, the depot).

The page (`index.html`) loads `data/stops.json`, today's day file, yesterday's (for trams after midnight) and, after 21:00, tomorrow's. If today isn't covered it says "Timetable data ends on DATE. Check NET." instead of showing times. `sw.js` caches the page and each day file it fetches, serves from the cache first and updates in the background, and prefetches the next two days, so after one visit the site opens instantly and works with no signal. Opening `index.html` directly from disk shows a fictional Beeston demo.

The page remembers, in the phone's own storage, the last stop it showed and whether location was used. On the next visit it opens on that stop (Middle Street the first time), then finds the nearest stops automatically if location is allowed or was used last time. Choosing a stop by hand, or refusing location, turns the automatic lookup off until "Use my location" is tapped again.

Walking time is straight-line distance with a 25% route allowance, plus 30% on the time, at the chosen pace, with a two-minute buffer.

## Build locally

```sh
python -m unittest discover -s tests        # parser and checks, on synthetic data
python build.py                             # timetable from bustimes.org (about a minute)
TNDS_FILE=path/to/EM.zip python build.py    # or from TNDS: a zip or folder of TransXChange XML files
cd public && python -m http.server 8000     # then open http://localhost:8000
```

`TNDS_MATCH=regex` limits which files in the zip are read (by file name), to speed up builds once NET's file names are known. Put a NaPTAN CSV at `stops.csv` to skip downloading it.

## Hosting on Render

`render.yaml` describes a static site (`nexttram-static`): build `pip install -r requirements.txt && python build.py`, publish `public`, with `data/*` and `sw.js` revalidated on every visit and the page cached for five minutes. Without TNDS settings the build reads bustimes.org. With them, it downloads TNDS by FTP from `ftp.tnds.basemap.co.uk` (folder `TNDSV2.5`, file `TNDS_REGION`, default `EM.zip` for the East Midlands) using `TNDS_USER` and `TNDS_PASS`. These two are set in the Render dashboard; never commit them.

`.github/workflows/daily-rebuild.yml` calls the site's Render deploy hook at 03:17 UTC every day, so the 21 days keep rolling forward and timetable changes are picked up within a day. It needs the hook URL as the `RENDER_DEPLOY_HOOK` repository secret.

What Tom needs to do:

1. In the Render dashboard, switch `nexttram-static` to build from `main` (it was created from the `claude/static-site` branch), and delete the suspended `nexttram-nottingham` web service once you're happy.
2. Add the static site's deploy hook URL as the `RENDER_DEPLOY_HOOK` secret in GitHub, so the daily rebuild runs.
3. Later: register for a TNDS account with Traveline, and set `TNDS_USER` and `TNDS_PASS` in the static site's environment.

## Checking it against reality

**bustimes.org source (14 Dec 2026):** the built day files matched bustimes.org's own stop pages for Middle Street and Old Market Square, both directions, in all 20 windows checked (the next 12 departures each, all the stop page shows): Tuesday 15 Dec at 07:00, Saturday 19 Dec at 16:00, Sunday 20 Dec at 12:00, and 26 and 28 Dec (Sunday times from 27 Dec, with the bank holiday notice). Earlier, 36 more windows read straight from the timetable pages, including late evening and after midnight, matched too. The data still follows NET's seasonal timetable: every 10 minutes Monday to Saturday daytime, every 15 on Sunday evenings, with 26 and 28 Dec corrected by `special-days.json` as before.

**TNDS reader:** not yet done; it has only been tested on synthetic TransXChange files. Before switching to it:

- Confirm which TNDS files hold NET and that its destinations match `KNOWN_DESTINATIONS` in `build.py`.
- Check whether TNDS's own bank holiday rules already get 26 and 28 Dec right, and record the result here.
- For Middle Street and Old Market Square, both directions, compare the next 20 departures for a weekday, a Sunday, 26 Dec and 28 Dec against bustimes.org's scheduled times and NET's seasonal timetable (30 Nov 2026 to 31 Jan 2027), and record the result here.
- Confirm the TNDS licence and attribution wording, and add it to the page footer.

## Limitations

- Published timetable only: no live running, cancellations or disruption. Check NET's service status.
- Bank holidays and special days depend on TNDS being right, plus `special-days.json` where it isn't.
- Until the TNDS login is set up, each build depends on bustimes.org's timetable page keeping its layout. If it changes, the build fails and the previous deploy stays live, but its 21 days of data then start to run out.
- Straight-line walking estimates, not routed distances. Platforms are grouped by stop name.
- The site is public to anyone with the URL.

### Earlier checks (14 Dec 2026, on bustimes.org data used by `server.py`)

bustimes.org's NET data (from TNDS, dated 11 Dec 2026) matched NET's seasonal timetable on normal days (every 10 minutes from each terminus 7am–9pm Mon–Sat, 15 minutes on Sunday evenings), and had no trams on Christmas Day, as NET says. It was wrong on two bank holidays: no departures on Boxing Day (26 Dec), and a mix of Sunday and weekday times on Monday 28 Dec, although NET runs a Sunday service on both.

## The old web service

`server.py` is the earlier version (scraping bustimes.org's stop pages for departures). It shares the stop parsing and special days with `build.py`, but it no longer works with `index.html`, which now reads static files the server doesn't serve; its Render service is suspended. Once the static site is live, `server.py` can be removed; `beautifulsoup4` stays while the build reads bustimes.org.

Sources: [bustimes.org](https://bustimes.org/) (interim timetable source); [NaPTAN](https://naptan.api.dft.gov.uk/swagger/index.html) (Open Government Licence v3); [Traveline National Dataset](https://www.travelinedata.org.uk/traveline-open-data/traveline-national-dataset/); [gov.uk bank holidays](https://www.gov.uk/bank-holidays.json); [NET service status](https://www.thetram.net/service-status); [NET seasonal timetable](https://support.thetram.net/support/solutions/articles/15000062917-seasonal-timetable-change-30th-november-31st-january).
