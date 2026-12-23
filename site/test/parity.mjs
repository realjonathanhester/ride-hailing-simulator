// Compares hosted.js over an exported level with a running rhs view of the same
// run, request by request.
//   node site/test/parity.mjs site/dist/ride-hailing-simulator/data/<level> http://127.0.0.1:<port>
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { isDeepStrictEqual } from "node:util";

const { createAPI } = createRequire(import.meta.url)("../web/hosted.js");
const [directory, live] = process.argv.slice(2);
const load = async name => JSON.parse(await readFile(`${directory}/${name}.json`, "utf8"));
const api = createAPI(load);
let checked = 0, failed = 0;

async function compare(path) {
  const response = await fetch(live + path);
  const want = await response.json();
  let got;
  try {
    got = await api(path);
  } catch (error) {
    got = { error: error.message };
  }
  checked++;
  if (!isDeepStrictEqual(got, want)) {
    failed++;
    console.log("DIFFERS", path);
  }
  return want;
}
// Up to count entries spread evenly over a list, including both ends.
const spread = (list, count) => [...new Set(Array.from({ length: count }, (_, i) => list[Math.round(i * (list.length - 1) / (count - 1))]))];

for (const path of ["/api/config", "/api/dashboard", "/api/decisions", "/api/decisions?run=a", "/api/compare", "/api/trips/unknown", "/api/supply/unknown"]) await compare(path);

const trips = (await load("trips")).rows, supply = (await load("supply")).rows;
for (const [endpoint, rows] of [["trips", trips], ["supply", supply]]) {
  const pages = Math.max(1, Math.ceil(rows.length / 100));
  for (const page of new Set([1, 2, pages, pages + 1])) await compare(`/api/${endpoint}?page=${page}`);
  // Every column the UI can sort by, both directions.
  for (const column of Object.keys(rows[0]).filter(c => c !== "full_polyline")) {
    for (const order of ["asc", "desc"]) await compare(`/api/${endpoint}?page=1&sort=${column}&order=${order}`);
  }
}
for (const field of ["status", "ridepool_type", "cancel_reason", "supply_id"]) {
  for (const value of spread([...new Set(trips.map(t => t[field]).filter(Boolean))].concat("none"), 4)) {
    await compare(`/api/trips?page=1&${field}=${encodeURIComponent(value)}&sort=wait_seconds&order=desc`);
  }
}
for (const trip of spread(trips, 100)) await compare(`/api/trips/${encodeURIComponent(trip.request_id)}`);
const meta = await load("meta");
for (const car of spread(supply, 50)) {
  const path = `/api/supply/${encodeURIComponent(car.supply_id)}`;
  await compare(path);
  for (const at of spread([meta.start_at, meta.start_at + 601, meta.start_at + 3333, meta.end_at], 4)) await compare(`${path}?at=${at}`);
}
// Exactly the windows viewer/ui/app.js asks for.
await compare("/api/playback?run=a");
for (let from = meta.start_at; from <= meta.end_at; from += meta.window_seconds) {
  await compare(`/api/playback?run=a&from=${from}&to=${Math.min(from + meta.window_seconds, meta.end_at)}`);
}
// The first hour is published without cars: the UI reads only its requests.
const overview = `/api/playback?run=a&from=${meta.start_at}&to=${meta.end_at}`;
const whole = await (await fetch(live + overview)).json();
checked++;
if (!isDeepStrictEqual(await api(overview), { ...whole, cars: [] })) {
  failed++;
  console.log("DIFFERS", overview);
}

console.log(`${checked} requests compared, ${failed} differ`);
process.exit(failed ? 1 : 0);
