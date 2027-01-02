# Hosted viewer

The source of https://jonathanhester.com/ride-hailing-simulator: an index page and the `rhs view` UI for one run at each demand
level, served as static files by a Cloudflare Worker (the same pattern as the `tahoe-youth-sports` Worker). It lives in its own
top-level folder because it is a deployment of the viewer, not part of the Go package.

| URL under `/ride-hailing-simulator` | Page |
| --- | --- |
| `/` | Index |
| `/<level>/` | Dashboard |
| `/<level>/playback`, `/<level>/trips`, `/<level>/supply` | Playback, trips and cars |
| `/matching-comparison/` | Three-way matching comparison at 64 requests per minute |

`<level>` is `1-request-per-minute`, then `2-requests-per-minute` and so on for 4, 8, 16, 32, 64, 128 and 256.

## What is committed and what is not

Committed: `worker.js`, `wrangler.toml`, `web/` (index page, matching comparison template and `hosted.js`), `export/`, `test/`, `manifest.json` and `matching_comparison.json`.

Not committed: `dist/`, about 1,660 files and 2.5 GB. `export/` writes it from the run output directories named in
`manifest.json`, and `wrangler deploy` uploads it as Worker assets. The export takes the UI from `viewer/ui` and every response from
the viewer's own HTTP handlers, so the numbers are the ones `rhs view` shows. It checks each input file's SHA-256 first and fails if
any output file is over the 25 MiB asset limit. No R2 bucket is needed.

The runs are the replicate 0 runs at K* (the smallest probed fleet meeting the service bar) of the road-routed (OSRM) rate ladder
summarised in `reports/insights_data/density_ladder_osrm_rates/`. Their raw outputs are **not in git**; today they are only under
`/workspace/rate_ladder_plan/ladder_run/cells` on the machine that ran them. Keep that directory, or a copy of the `k_<fleet>/output` folders the manifest names, or the site cannot be rebuilt.

## Matching comparison

`/ride-hailing-simulator/matching-comparison/` is linked from the index and from every view of the 64 requests per minute level.
The export computes it from the absolute paths in `matching_comparison.json`, checking each source file's SHA-256 before replacing
the previous export. Keep copies of those files, or update the paths when moving them.

All three configurations use the same 1,532 shifts and 7,680 requests at 64 requests per minute, replicate 0, with OSRM:
the naive matcher with driver assignment queueing, the matcher with all improvements, and the replay-verified perfect-foresight
schedule. This is report section 6.1 and Table 5. The existing 64 requests per minute viewer uses a different fleet (1,703 shifts).

The perfect-foresight assignments contain only the request, the car, the pickup time and the wait, and its metrics are fleet-wide
totals. They do not contain the assignment times, dropoff times, per-car time and distance totals, or supply events that the
viewer's Trips, Supply and Playback views need, so this page shows the aggregate comparison only.

Worker routing tests: `node --test site/test/worker.test.mjs`.

## Differences from `rhs view`

- `hosted.js` answers `/api/...` in the browser, repeating the server's filtering, sorting and paging.
- Trip and car pages are grouped into shard files. Playback files are one window long, or shorter where a window would be too large.
- The one-hour playback request, which the UI makes only to fit the map, is published without its cars.
- There is no run comparison, as with `rhs view` without `-compare`.
- `dispatch_decisions.csv` is not published: the viewer does not read it (it derives decisions from the supply event log).
- Maps are enabled: the Worker adds the `GOOGLE_MAPS_BROWSER_KEY` secret to each level's `config.json`.

## Maps

No Google Maps key is committed or exported. Without one, playback shows its counters and controls but no map. To enable maps,
create a **separate** browser key limited to the Maps JavaScript API and to the referrers `https://jonathanhester.com/*` and
`https://www.jonathanhester.com/*`, set a quota, and store it as a Worker secret. Visitors can read any browser key, so do not reuse
the local development key.

```sh
npx wrangler secret put GOOGLE_MAPS_BROWSER_KEY
```

## Build, check and deploy

From the repository root:

```sh
go run ./site/export -runs-root /workspace/rate_ladder_plan/ladder_run/cells   # writes site/dist and prints the sizes

# Parity with the local viewer, one level at a time:
go run ./cmd/rhs view -settings /dev/null -port 8080 -output /workspace/rate_ladder_plan/ladder_run/cells/<run_directory> &
node site/test/parity.mjs site/dist/ride-hailing-simulator/data/<level> http://127.0.0.1:8080

cd site
npx wrangler@4 dev      # http://127.0.0.1:8787/ride-hailing-simulator/
npx wrangler@4 deploy   # publishes to production
```

`deploy` needs a Cloudflare login (`npx wrangler login`, or `CLOUDFLARE_API_TOKEN`) with Workers edit and Workers Routes edit on the
`jonathanhester.com` zone. The routes are in `wrangler.toml`; no DNS change is needed while the zone already proxies the host names.
Deploying replaces whatever the domain serves at `/ride-hailing-simulator*` today.

## Adding a level

In `manifest.json`, set the level's entry to `"published": true` and add `fleet_size` (its K*), `run_directory` (that run's `output`
folder, absolute or relative to `-runs-root`) and `sha256` of `trips.csv`, `supply_event_log.csv`, `supply_summary.csv`,
`run_summary.csv` and `run_metadata.csv`. The run must have been kept with `trips.csv` and the event log. Export, run the parity
check and deploy. The export fails if one file is over the 25 MiB asset limit; for playback it first tries shorter files (300, 150
or 60 seconds instead of the 900-second window), which `hosted.js` joins back into the windows the UI asks for. At 256 requests per
minute the playback files are 300 seconds long, and the largest file is about 24.2 MB.
