# NextTram Nottingham · prototype 0.2 · Render

Open `index.html` directly from disk to see a fictional Beeston demo with sample times; it is not usable for real travel. Served by `server.py`, the page has no demo: it loads real stops and scheduled departures. For the timetable-connected prototype:

```sh
python -m venv .venv
source .venv/bin/activate # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python server.py
```

Open http://localhost:8765. The server downloads NaPTAN's area 940 CSV, filters Nottingham NET platform codes (skipping platforms NaPTAN marks inactive or deleted), groups platforms, and serves scheduled departures by requesting the date/time-specific public stop page at bustimes.org. If needed, download the NaPTAN CSV from https://naptan.dft.gov.uk/ and place it as `stops.csv` beside server.py. Location stays in the browser; only selected public platform IDs reach the local server. The server binds localhost by default, or 0.0.0.0 when Render supplies PORT. For iPhone use, deploy behind HTTPS (Render provides this). No GPS location is required when selecting a stop manually.

Each platform is headed with where its trams are going, taken from its next departures (for example "Towards Phoenix Park or Hucknall"). Until departures load, or if none are returned, it shows a label derived from NaPTAN instead: the direction of travel ("North-east bound") where NaPTAN gives one, otherwise the platform number.

## Deploy to Render

1. The code lives at the root of the `nexttram-nottingham` GitHub repository. Note that this repository is currently **public**; make it private in GitHub's settings if you do not want the code visible.
2. In Render, create a Blueprint from the repository. Alternatively create a Python Web Service and configure it manually:
   - Build: `pip install -r requirements.txt`
   - Start: `python server.py`
   - Health check: `/healthz`
3. The Blueprint defaults to Free compute to avoid an unexpected charge. Free instances sleep when idle, so the first visit afterwards waits for a restart and for the NaPTAN stop list (about 640 KB) to download again; select an always-on paid instance if that matters. No database or API key is needed. Render supplies `PORT` and HTTPS.
4. Open the generated HTTPS URL, allow location, and verify several departures against the current NET timetable. `GET /healthz` checks process health only, not upstream availability.

This is a personal-test build. Even a private GitHub repository does **not** make a Render web service private: anyone with the URL can use it. Do not advertise the URL or rely on departure data until upstream usage permissions and actual schedules have been verified. A public service should use licensed locally imported timetable data instead of on-demand scraping. No PWA service worker or persistent preferences yet.

## Limitations
- Network integration was tested against live NaPTAN and bustimes.org data on 14 Dec 2026: 50 stops and 97 active platforms were found, and departures parsed correctly at Middle Street and Old Market Square. Both are third-party sources whose format can change without notice, so the parsers may need adjusting later. Never treats sample times as actual schedules. Source errors are shown in the app. If the stop list cannot be loaded the page says so, and Refresh tries again.
- Timetable data comes from bustimes.org, which uses the Traveline National Dataset (its NET data was dated 11 Dec 2026). Checked on 14 Dec 2026 against NET's seasonal timetable (30 Nov 2026–31 Jan 2027): normal days match (every 10 minutes from each terminus 7am–9pm Mon–Sat, 15 minutes on Sunday evenings), and Christmas Day correctly has no trams. Two bank holidays are wrong in the data: Boxing Day (26 Dec) has no departures, and Monday 28 Dec mixes Sunday and weekday times, although NET runs a Sunday service on both. The server corrects this with NET's published Christmas arrangements, held in `SPECIAL_DAYS` in `server.py`: no trams on Christmas Day, and on 26 Dec, 28 Dec and 1 Jan it serves the times of a nearby Sunday, with a note in the app. That table only covers Christmas 2026 and must be updated each year. Cancellations are not included. Confirm against NET before travel. No real-time tracking. Midnight is handled heuristically from sequential scheduled clock times; DST transitions have not been validated.
- Platform grouping by common name, straight-line walking estimates with a 25% route uplift plus 30% added to the walking time (so 1.625 × straight-line distance at the chosen pace), two-minute buffer. Not routed walking distances. Demo includes two verified approximate stop locations, not the entire network.
- Personal test only: requests are serialized, spaced by two seconds and cached for 90 seconds, so the first load of three nearby stops (six platforms) takes around 10 seconds to fill in. Failed requests are not cached and are retried on the next refresh. Before public deployment, check upstream usage terms and ideally replace scraping with licensed Traveline TNDS data imported locally, including date-specific exceptions.

Sources: https://naptan.api.dft.gov.uk/swagger/index.html (NaPTAN, OGL v3); https://bustimes.org/data (data sources); https://www.travelinedata.org.uk/traveline-open-data/traveline-national-dataset; https://www.thetram.net/service-status; https://support.thetram.net/support/solutions/articles/15000062917-seasonal-timetable-change-30th-november-31st-january.
