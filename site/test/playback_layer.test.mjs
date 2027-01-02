// Run from the repository root: node --test site/test/playback_layer.test.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

async function loadPlaybackHelpers() {
  const source = await readFile(new URL("../../viewer/ui/app.js", import.meta.url), "utf8");
  const noop = () => {};
  const stubEl = { innerHTML: "", textContent: "", title: "", classList: { add: noop, toggle: noop } };
  const sandbox = {
    window: { RHS_BASE: "", addEventListener: noop, devicePixelRatio: 1 },
    document: {
      getElementById: () => stubEl,
      addEventListener: noop,
      createElement: () => ({ style: {} }),
      head: { appendChild: noop },
    },
    location: { href: "http://localhost/playback", pathname: "/playback", origin: "http://localhost" },
    history: { pushState: noop, replaceState: noop },
    fetch: () => new Promise(() => {}),
    URL,
    URLSearchParams,
    Intl,
    Math,
    Date,
    Map,
    Set,
    WeakMap,
    Float64Array,
    Object,
    Array,
    Number,
    String,
    RegExp,
    Error,
    Promise,
    encodeURIComponent,
    decodeURIComponent,
    requestAnimationFrame: noop,
    cancelAnimationFrame: noop,
    performance: { now: () => 0 },
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(source, sandbox, { filename: "viewer/ui/app.js" });
  return { helpers: sandbox.window.__rhsPlayback, source };
}

const { helpers, source } = await loadPlaybackHelpers();

test("pathMetrics caches cumulative lengths and alongPath interpolates accurately", () => {
  const path = [
    { lat: 30.26, lng: -97.74 },
    { lat: 30.27, lng: -97.74 },
    { lat: 30.27, lng: -97.73 },
  ];
  const m1 = helpers.pathMetrics(path);
  const m2 = helpers.pathMetrics(path);
  assert.equal(m1, m2, "pathMetrics should cache per path array");
  assert.ok(m1.total > 1500);

  const [startPt] = helpers.alongPath(path, 0);
  const [endPt] = helpers.alongPath(path, 1);
  const [midPt] = helpers.alongPath(path, 0.5);
  assert.ok(Math.abs(startPt.lat - 30.26) < 1e-6);
  assert.ok(Math.abs(endPt.lng - (-97.73)) < 1e-6);
  assert.ok(midPt.lat >= 30.26 && midPt.lat <= 30.27);
  assert.ok(midPt.lng >= -97.74 && midPt.lng <= -97.73);
});

test("findCarSegment uses binary search and carries non-offline state across brief gaps", () => {
  const segments = [
    { start_at: 100, end_at: 200, state: "idle" },
    { start_at: 201, end_at: 300, state: "en_route" },
    { start_at: 300, end_at: 400, state: "on_trip" },
  ];
  assert.equal(helpers.findCarSegment(segments, 150, 150, 500)?.state, "idle");
  assert.equal(helpers.findCarSegment(segments, 200.5, 200.5, 500)?.state, "idle");
  assert.equal(helpers.findCarSegment(segments, 350, 350, 500)?.state, "on_trip");
  assert.equal(helpers.findCarSegment(segments, 50, 50, 500), null);
});

test("createWindowBuffer double-buffers, deduplicates, prefetches, and evicts old windows", async () => {
  const calls = [];
  const resolvers = new Map();
  const buf = helpers.createWindowBuffer({
    start: 1000,
    end: 5000,
    windowSeconds: 900,
    loadWindow: (from, to) => {
      calls.push([from, to]);
      return new Promise(resolve => resolvers.set(from, resolve));
    },
  });

  const p1 = buf.ensure(1000);
  const p2 = buf.ensure(1200); // same window 1000..1900
  assert.equal(p1, p2, "concurrent requests for the same window should deduplicate");
  assert.equal(buf.getReady(1000), null);
  assert.equal(calls.length, 1);

  resolvers.get(1000)({ from: 1000, to: 1900, cars: [], requests: [] });
  await p1;
  assert.ok(buf.getReady(1000));

  buf.prefetchAround(1500, 60); // past midpoint -> prefetches +900 and +1800
  assert.deepEqual(calls.slice(1), [[1900, 2800], [2800, 3700]]);
  resolvers.get(1900)({ from: 1900, to: 2800, cars: [], requests: [] });
  resolvers.get(2800)({ from: 2800, to: 3700, cars: [], requests: [] });
  await Promise.all([buf.ensure(1900), buf.ensure(2800)]);

  // Advance to window 3700: window 1000 and 1900 should be evicted.
  buf.prefetchAround(3700, 60);
  assert.equal(buf.getReady(1000), null);
  assert.equal(buf.getReady(1900), null);
  assert.ok(buf.getReady(2800));
});

test("computePlaybackFrame carries last known car state across loading chunk boundaries", () => {
  const tracks = new Map();
  const lastKnownCars = new Map();
  const data = {
    cars: [
      {
        supply_id: "car_1",
        segments: [
          {
            start_at: 1000,
            end_at: 1950,
            from: { lat: 30.26, lng: -97.74 },
            to: { lat: 30.27, lng: -97.73 },
            state: "on_trip",
            riders_aboard: 1,
          },
        ],
      },
      {
        supply_id: "car_2",
        segments: [
          {
            start_at: 1000,
            end_at: 1900,
            from: { lat: 30.25, lng: -97.75 },
            to: { lat: 30.25, lng: -97.75 },
            state: "idle",
            riders_aboard: 0,
          },
        ],
      },
    ],
    requests: [
      {
        request_id: "req_1",
        status: "completed",
        requested_at: 1000,
        pickup_at: 1100,
        dropoff_at: 2000,
        origin: { lat: 30.26, lng: -97.74 },
        destination: { lat: 30.27, lng: -97.73 },
      },
    ],
  };

  const f1 = helpers.computePlaybackFrame({ data, now: 1890, end: 5000, tracks, lastKnownCars, lastRequests: [] });
  assert.equal(f1.carried, false);
  assert.equal(f1.carsList.length, 2);
  assert.equal(f1.requestsList.length, 1);
  assert.equal(f1.active, 1);

  // Simulate crossing 1900 before next chunk resolves (data === null): zero cars should drop.
  const f2 = helpers.computePlaybackFrame({ data: null, now: 1920, end: 5000, tracks, lastKnownCars, lastRequests: f1.requestsList });
  assert.equal(f2.carried, true);
  assert.equal(f2.carsList.length, 2, "all cars must be carried across loading chunk boundary");
  assert.equal(f2.requestsList.length, 1);
  const c1After = f2.carsList.find(c => c.supply_id === "car_1");
  const c1Before = f1.carsList.find(c => c.supply_id === "car_1");
  assert.ok(c1After.lat > c1Before.lat, "in-progress segment continues interpolating during carry-over");
});

test("createMercatorProjector projects bounds corners accurately", () => {
  const sw = { lat: 30.1, lng: -97.9 };
  const ne = { lat: 30.5, lng: -97.5 };
  const proj = helpers.createMercatorProjector(sw, ne, { x: 0, y: 800 }, { x: 1200, y: 0 });
  assert.ok(Math.abs(proj.x(sw.lng) - 0) < 1e-6);
  assert.ok(Math.abs(proj.y(sw.lat) - 800) < 1e-6);
  assert.ok(Math.abs(proj.x(ne.lng) - 1200) < 1e-6);
  assert.ok(Math.abs(proj.y(ne.lat) - 0) < 1e-6);
});

test("viewer keeps legend colors and driver assignment queueing wording", () => {
  assert.ok(source.includes("driver assignment queueing"));
  for (const state of ["idle", "en_route", "on_trip", "going_offline", "repositioning", "offline"]) {
    assert.ok(source.includes(state), "missing state " + state);
  }
});
