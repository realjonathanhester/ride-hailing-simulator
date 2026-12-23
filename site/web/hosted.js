// Runs before viewer/ui/app.js on the hosted site. It answers the viewer's
// /api/... requests from the static files written by site/export, repeating the
// Go server's handling of query parameters (viewer/server.go) in the browser.
"use strict";
(() => {
  const root = "/ride-hailing-simulator";

  // ---------- Query handling, mirrored from viewer/server.go ----------
  const integer = v => /^[+-]?\d+$/.test(v) ? Number(v) : null;
  const numeric = v => /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(v) ? Number(v) : null;
  function less(a, b) {
    const x = numeric(a), y = numeric(b);
    if (x !== null && y !== null) return x < y;
    if ((x !== null) !== (y !== null)) return x !== null; // numbers before empty cells
    return a < b;
  }
  function sortRows(rows, column, order) {
    if (!column) return rows;
    const before = (a, b) => order === "desc" ? less(b[column] || "", a[column] || "") : less(a[column] || "", b[column] || "");
    return [...rows].sort((a, b) => before(a, b) ? -1 : before(b, a) ? 1 : 0); // Array sort is stable
  }
  function paginate(query, rows) {
    let page = integer(query.get("page") || "") || 0, size = integer(query.get("page_size") || "") || 0;
    if (page < 1) page = 1;
    if (size < 1 || size > 1000) size = 100;
    const start = Math.min((page - 1) * size, rows.length);
    return { total: rows.length, page, page_size: size, rows: rows.slice(start, start + size) };
  }
  // 32-bit FNV-1a; site/export uses the same hash to assign ids to shards.
  function shard(id, count) {
    let hash = 0x811c9dc5;
    for (const byte of new TextEncoder().encode(id)) hash = Math.imul(hash ^ byte, 0x01000193) >>> 0;
    return hash % count;
  }
  // viewer/views.go positionAt: linear in time between the two rows around at.
  function positionAt(events, at) {
    const where = row => row.lat === "" || row.lng === "" ? null : { lat: Number(row.lat), lng: Number(row.lng) };
    let previous = null;
    for (const { row } of events) {
      const eventAt = Number(row.at);
      if (eventAt >= at) {
        if (!previous || eventAt === at) return where(row);
        const from = where(previous), to = where(row);
        const fraction = (at - Number(previous.at)) / (eventAt - Number(previous.at));
        return { lat: from.lat + (to.lat - from.lat) * fraction, lng: from.lng + (to.lng - from.lng) * fraction };
      }
      previous = row;
    }
    return previous && where(previous);
  }

  // Joins the responses for consecutive intervals into the response for their
  // union, keeping the server's order (viewer/playback.go).
  function mergePlayback(chunks) {
    const cars = new Map(), requests = new Map();
    for (const chunk of chunks) {
      for (const car of chunk.cars) {
        if (!cars.has(car.supply_id)) cars.set(car.supply_id, { ...car, segments: new Map() });
        const segments = cars.get(car.supply_id).segments;
        for (const segment of car.segments) segments.set(segment.start_at, segment);
      }
      for (const request of chunk.requests) requests.set(request.request_id, request);
    }
    const order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
    return {
      ...chunks[0],
      cars: [...cars.values()].sort((a, b) => order(a.supply_id, b.supply_id))
        .map(car => ({ ...car, segments: [...car.segments.values()].sort((a, b) => a.start_at - b.start_at) })),
      requests: [...requests.values()].sort((a, b) => a.requested_at - b.requested_at || order(a.request_id, b.request_id)),
    };
  }

  // createAPI returns the replacement for app.js's api(). load(name) resolves
  // to the parsed data file; it is a parameter so tests can read from disk.
  function createAPI(load) {
    const cache = new Map();
    const get = name => {
      if (!cache.has(name)) cache.set(name, load(name).catch(error => { cache.delete(name); throw error; }));
      return cache.get(name);
    };
    return async function api(path) {
      const url = new URL(path, "https://viewer.invalid");
      const query = url.searchParams;
      const [, endpoint, ...rest] = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
      const id = rest[0];
      if (endpoint === "config" || endpoint === "dashboard" || endpoint === "decisions") return get(endpoint);
      if (endpoint === "compare") throw new Error("no comparison run; start with -compare");
      if (endpoint === "trips" && id === undefined) {
        const rows = (await get("trips")).rows.filter(trip => ["status", "ridepool_type", "cancel_reason", "supply_id"]
          .every(field => !query.get(field) || trip[field] === query.get(field)));
        return paginate(query, sortRows(rows, query.get("sort"), query.get("order")));
      }
      if (endpoint === "supply" && id === undefined) {
        return paginate(query, sortRows((await get("supply")).rows, query.get("sort"), query.get("order")));
      }
      if (endpoint === "trips" || endpoint === "supply") {
        const meta = await get("meta");
        const count = endpoint === "trips" ? meta.trip_shards : meta.supply_shards;
        const views = await get(`${endpoint === "trips" ? "trip" : "supply"}-shards/${shard(id, count)}`);
        if (!Object.hasOwn(views, id)) throw new Error(endpoint === "trips" ? "unknown request_id" : "unknown supply_id");
        const at = integer(query.get("at") || "");
        if (endpoint === "trips" || at === null) return views[id];
        const position = positionAt(views[id].events, at);
        return position ? { ...views[id], position_at: position } : views[id];
      }
      if (endpoint === "playback") {
        const meta = await get("meta");
        const bound = name => {
          if (!query.get(name)) return null;
          const value = integer(query.get(name));
          if (value === null) throw new Error(`${name} must be an integer epoch`);
          return value;
        };
        const from = bound("from") ?? meta.start_at;
        let to = bound("to") ?? from + meta.window_seconds;
        if (to < from) throw new Error("to is before from");
        to = Math.min(to, from + meta.maximum_window_seconds);
        if (to > meta.end_at && meta.end_at >= from) to = meta.end_at;
        if (from === meta.start_at && to - from > meta.window_seconds && to === Math.min(from + meta.maximum_window_seconds, meta.end_at)) return get("playback/overview");
        // Every other window the UI asks for starts on a chunk boundary and ends on
        // one or at the end of the run, so the chunks cover it exactly.
        const first = (from - meta.start_at) / meta.chunk_seconds;
        const aligned = to === meta.end_at || (to - meta.start_at) % meta.chunk_seconds === 0;
        if (!Number.isInteger(first) || first < 0 || from > meta.end_at || !aligned) throw new Error("this playback window is not published");
        const after = Math.max(first + 1, Math.ceil((to - meta.start_at) / meta.chunk_seconds));
        const chunks = [];
        for (let i = first; i < after; i++) chunks.push(get(`playback/${i}`));
        return { ...mergePlayback(await Promise.all(chunks)), from, to };
      }
      throw new Error("unknown endpoint");
    };
  }

  if (typeof module !== "undefined") { module.exports = { createAPI, shard }; return; }

  // ---------- Browser setup ----------
  const level = location.pathname.split("/")[2];
  window.RHS_BASE = `${root}/${level}`;
  window.RHS_MAPS_NOTICE = "Maps are not enabled on this public site. To see the map, run rhs view locally with your own Google Maps key.";
  window.RHS_API = createAPI(async name => {
    const response = await fetch(`${root}/data/${level}/${name}.json`);
    if (!response.ok) throw new Error(`could not load ${name}: ${response.status}`);
    return response.json();
  });
  // app.js writes root-relative links ("/trips/..."). Prefix them so that
  // opening one in a new tab stays inside this demand level.
  const rewrite = () => document.querySelectorAll('#app a[href^="/"]').forEach(a => {
    const href = a.getAttribute("href");
    if (!href.startsWith(root + "/")) a.setAttribute("href", window.RHS_BASE + href);
  });
  new MutationObserver(rewrite).observe(document.getElementById("app"), { childList: true, subtree: true });
})();
