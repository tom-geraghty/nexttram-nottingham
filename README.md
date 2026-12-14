# NextTram Nottingham · prototype 0.2 · Render

Open `index.html` directly to try the fictional Beeston demo. It is not usable for real travel. For the timetable-connected prototype:

```sh
python -m venv .venv
source .venv/bin/activate # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python server.py
```

Open http://localhost:8765. The server downloads NaPTAN's area 940 CSV, filters Nottingham NET platform codes, groups platforms, and serves scheduled departures by requesting the date/time-specific public stop page at bustimes.org. If needed, download the NaPTAN CSV from https://naptan.dft.gov.uk/ and place it as `stops.csv` beside server.py. Location stays in the browser; only selected public platform IDs reach the local server. The server binds localhost by default, or 0.0.0.0 when Render supplies PORT. For iPhone use, deploy behind HTTPS. This version is not deployed. No GPS location is required when selecting a stop manually.

## Deploy to Render

1. Create a private GitHub repository called `nexttram-nottingham` and add these files at the repository root.
2. In Render, create a Blueprint from the repository. Alternatively create a Python Web Service and configure it manually:
   - Build: `pip install -r requirements.txt`
   - Start: `python server.py`
   - Health check: `/healthz`
3. The Blueprint defaults to Free compute to avoid an unexpected charge; select an always-on paid instance if desired. No database or API key is needed. Render supplies `PORT` and HTTPS.
4. Open the generated HTTPS URL, allow location, and verify several departures against the current NET timetable. `GET /healthz` checks process health only, not upstream availability.

This is a personal-test build. A private GitHub repository does **not** make a Render web service private. Do not advertise the URL or rely on departure data until upstream usage permissions and actual schedules have been verified. A public service should use licensed locally imported timetable data instead of on-demand scraping. No PWA service worker or persistent preferences yet.

## Limitations
- Network integration is unverified: the build environment has no outbound network. The public HTML table and NaPTAN API docs were inspected, but the parser may require adjustments. Never treats sample times as actual schedules. Source errors are shown in the app. If stop download fails the UI remains in labeled demo mode.
- Timetable source may not reflect the seasonal amendments (30 Nov 2026–31 Jan 2027), cancellations or special days. Confirm against NET before travel. No real-time tracking. Midnight is handled heuristically from sequential scheduled clock times; DST transitions have not been validated.
- Platform grouping by common name, straight-line walking estimates with 25% uplift, two-minute buffer. Not routed walking distances. Demo includes two verified approximate stop locations, not the entire network.
- Personal test only: requests are serialized, spaced by two seconds and cached for 90 seconds. Before public deployment, check upstream usage terms and ideally replace scraping with licensed Traveline TNDS data imported locally, including date-specific exceptions. No public service is currently running.

Sources: https://naptan.api.dft.gov.uk/swagger/index.html (NaPTAN, OGL v3); https://bustimes.org/data (data sources); https://www.travelinedata.org.uk/traveline-open-data/traveline-national-dataset; https://www.thetram.net/service-status; https://support.thetram.net/support/solutions/articles/15000062917-seasonal-timetable-change-30th-november-31st-january.
