// Plain-JS single-page app for rhs view. Every number comes from /api/...;
// the browser never computes aggregates or loads a whole table.
"use strict";

let config = null;
// A static host (site/) serves the same UI under a path prefix and answers
// /api/... from exported files. rhs view sets neither, so both are unused there.
const base = window.RHS_BASE || "";
const inBase = path => !base || path.startsWith(base + "/");
const app = document.getElementById("app");
const stateColors = { idle: "#9e9e9e", en_route: "#1e66d0", on_trip: "#2e9d4f", going_offline: "#f08c00", repositioning: "#8e44ad", offline: "#444" };

function escapeHTML(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
async function api(path) {
  if (window.RHS_API) return window.RHS_API(path);
  const response = await fetch(path);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || body.message || response.statusText);
  return body;
}
// ---------- Time ----------
// Simulated times are shown as a T+ offset plus the local wall-clock time in
// the zone the server resolved (config.timezone: -timezone flag, viewer.toml,
// run_metadata), or the browser's zone when that is empty.
let timeFormats = null;
function displayTimezone() { return config.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone; }
function timeFormat() {
  if (!timeFormats) {
    const timeZone = displayTimezone();
    timeFormats = {
      full: new Intl.DateTimeFormat("en-US", { timeZone, weekday: "short", month: "short", day: "numeric", year: "numeric",
        hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short" }),
      compact: new Intl.DateTimeFormat("en-US", { timeZone, hour: "numeric", minute: "2-digit", second: "2-digit" }),
      parts: new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    };
  }
  return timeFormats;
}
// "Wed Jan 7 2026, 5:38:24 AM CST"
function localFull(epoch) {
  const p = Object.fromEntries(timeFormat().full.formatToParts(new Date(Number(epoch) * 1000)).map(x => [x.type, x.value]));
  return `${p.weekday} ${p.month} ${p.day} ${p.year}, ${p.hour}:${p.minute}:${p.second} ${p.dayPeriod} ${p.timeZoneName}`;
}
const localCompact = epoch => timeFormat().compact.format(new Date(Number(epoch) * 1000));
function tOffset(epoch) {
  const t = Number(epoch) - config.simulation_start_at;
  return `T${t >= 0 ? "+" : ""}${t}`;
}
// Plain text for titles and other non-HTML places.
const timeText = epoch => `${tOffset(epoch)} · ${localFull(epoch)}`;
// mode "full" (default): T+20304 · Wed Jan 7 2026, 5:38:24 AM CST.
// mode "compact" for dense tables: T+20304 · 5:38:24 AM, full date in the tooltip.
function offset(epoch, mode = "full") {
  if (epoch === "" || epoch === undefined || epoch === null) return "";
  const title = `${localFull(epoch)} (epoch ${epoch})`;
  const local = mode === "compact" ? localCompact(epoch) : localFull(epoch);
  return `<span class="sim-time" title="${escapeHTML(title)}">${tOffset(epoch)} <span class="local-time">· ${escapeHTML(local)}</span></span>`;
}
// Wall-clock fields of an epoch in the display zone.
function zonedParts(epoch) {
  const p = Object.fromEntries(timeFormat().parts.formatToParts(new Date(epoch * 1000)).map(x => [x.type, Number(x.value)]));
  return { year: p.year, month: p.month, day: p.day, hour: p.hour % 24, minute: p.minute, second: p.second };
}
// Epoch for a wall-clock time in the display zone (two passes settle DST offsets).
function zonedEpoch(year, month, day, hour, minute, second) {
  const wanted = Date.UTC(year, month - 1, day, hour, minute, second) / 1000;
  let guess = wanted;
  for (let i = 0; i < 2; i++) {
    const p = zonedParts(guess);
    guess += wanted - Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
  }
  return guess;
}
// Parses jump-box text: "T+600", "600" (offset), an epoch, "17:30[:15]" (local
// time on the playhead's date) or "2026-01-07 17:30[:15]". Returns null if invalid.
function parseJump(text, start, now) {
  const m = text.match(/^T?\+?(-?\d+)$/i);
  if (m) { const v = Number(m[1]); return /^T/i.test(text) || v < start ? start + v : v; }
  const local = text.match(/^(?:(\d{4})-(\d{1,2})-(\d{1,2})[ T])?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap]\.?m\.?)?$/i);
  if (!local) return null;
  let hour = Number(local[4]);
  if (local[7]) { if (hour < 1 || hour > 12) return null; hour = hour % 12 + (/^p/i.test(local[7]) ? 12 : 0); }
  if (hour > 23 || Number(local[5]) > 59 || Number(local[6] || 0) > 59) return null;
  const day = local[1] ? { year: Number(local[1]), month: Number(local[2]), day: Number(local[3]) } : zonedParts(Math.round(now));
  return zonedEpoch(day.year, day.month, day.day, hour, Number(local[5]), Number(local[6] || 0));
}
function fmt(v) {
  if (v === null || v === undefined || v === "") return "n/a";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(4);
  return escapeHTML(v);
}
const tripLink = id => id ? `<a href="/trips/${encodeURIComponent(id)}">${escapeHTML(id)}</a>` : "";
const supplyLink = id => id ? `<a href="/supply/${encodeURIComponent(id)}">${escapeHTML(id)}</a>` : "";
const isTimeField = f => f.endsWith("_at");

// Human-readable labels for metric and field keys. The precise definition
// stays linked (metrics) or in the tooltip (the raw key).
const labelOverrides = {
  on_trip_time_share: "On Trip, share of time", en_route_time_share: "En Route, share of time", idle_time_share: "Idle, share of time",
  on_trip_distance_share: "On Trip, share of distance", en_route_distance_share: "En Route, share of distance", idle_distance_share: "Idle, share of distance",
  deadhead_distance_share: "Deadhead Distance Share", shared_trip_rate: "Shared Trip Rate (Match Rate)",
  rider_meters_per_supply_meter: "Rider Meters per Supply Meter", rider_meters_driven_per_supply_meter: "Rider Meters Driven per Supply Meter",
  requests_served_per_supply_hour: "Requests Served per Supply Hour", request_id: "Request", supply_id: "Car",
  max_co_riders: "Max Co-riders", max_riders_aboard: "Max Riders Aboard", ridepool_type: "Ridepool Type",
  forward_dispatch_rate: "Driver Assignment Queueing Rate",
  supply_utilization: "Supply Utilization", repositioning: "Repositioning", rider_wait: "Rider Wait", rider_inconvenience: "Rider Inconvenience",
};
const wordOverrides = { eta: "ETA", p90: "P90", id: "ID", sha256: "SHA-256", a: "A", b: "B" };
function label(key) {
  if (labelOverrides[key]) return labelOverrides[key];
  // Matcher settings are prefixed with the matcher name, as in dispatch.reposition_enabled.
  const dot = String(key).indexOf(".");
  if (dot > 0) return `${label(key.slice(0, dot))}: ${label(key.slice(dot + 1))}`;
  let words = String(key).split("_");
  const stat = ["mean", "median", "p90", "max"].includes(words[words.length - 1]) ? words.pop() : "";
  const unit = { seconds: "(s)", meters: "(m)" }[words[words.length - 1]] || "";
  if (unit) words.pop();
  if (stat) words.push(stat);
  if (unit) words.push(unit);
  return words.map(w => wordOverrides[w] || (w.charAt(0).toUpperCase() + w.slice(1))).join(" ").replace(" At ", " at ");
}
// runName is a run's label in comparisons: its output directory name, or
// "A"/"B" when the viewer does not know it.
function runName(side) {
  const name = side === "a" ? config.label_a : config.label_b;
  return name ? `${side.toUpperCase()}: ${name}` : side.toUpperCase();
}
// runHeading is "A: <label> (baseline)" or "B: <label> (candidate)".
function runHeading(side) {
  const role = side === "a" ? "baseline" : "candidate";
  return `${runName(side)} (${role})`;
}

const labelHTML = key => `<span title="${escapeHTML(key)}">${escapeHTML(label(key))}</span>`;

// Pie chart drawn with a CSS conic-gradient; percent in the legend and on hover.
function pieHTML(title, slices) {
  const total = slices.reduce((n, s) => n + (s.value || 0), 0);
  if (!total) return `<section><strong>${escapeHTML(title)}</strong><p>n/a</p></section>`;
  let start = 0;
  const stops = slices.map(s => {
    const end = start + (s.value || 0) / total * 100;
    const stop = `${s.color} ${start}% ${end}%`;
    start = end;
    return stop;
  });
  return `<section class="pie-block"><strong>${escapeHTML(title)}</strong>
    <div class="pie" style="background: conic-gradient(${stops.join(", ")})" role="img" aria-label="${escapeHTML(title)}"></div>
    <ul class="legend">${slices.map(s => `<li title="${escapeHTML(s.key)}"><span class="swatch" style="background:${s.color}"></span>
      ${escapeHTML(label(s.key))}: <strong>${((s.value || 0) / total * 100).toFixed(1)}%</strong></li>`).join("")}</ul></section>`;
}

// Brief trip info for a map marker's InfoWindow.
function infoHTML(trip, stopType, at) {
  if (!trip) return "";
  const row = (k, v) => `<tr><td>${k}</td><td>${v}</td></tr>`;
  return `<div class="info"><strong>${escapeHTML(trip.request_id)}</strong><table>
    ${stopType ? row(escapeHTML(stopType), offset(at)) : ""}
    ${row("Status", escapeHTML(trip.status))}
    ${row("Wait", trip.wait_seconds !== "" ? `${escapeHTML(trip.wait_seconds)} s` : "n/a")}
    ${row("Direct", `${fmt(trip.direct_distance_meters)} m · ${fmt(trip.direct_duration_seconds)} s`)}
    ${row("Actual", trip.status === "completed" ? `${fmt(trip.trip_distance_meters)} m · ${fmt(trip.trip_duration_seconds)} s` : "n/a")}
    </table><a href="/trips/${encodeURIComponent(trip.request_id)}">Open trip</a></div>`;
}

function histogramHTML(buckets, otherBuckets) {
  const all = [...(buckets || []), ...(otherBuckets || [])];
  const most = Math.max(1, ...all.map(b => b.count));
  const bars = (list, cls) => (list || []).map(b =>
    `<div class="${cls}" style="height:${(b.count / most) * 100}%" title="${b.lower}–${b.upper}: ${b.count}"></div>`).join("");
  return `<div class="histogram">${bars(buckets, "")}${otherBuckets ? bars(otherBuckets, "b") : ""}</div>`;
}

// A metric value formatted by its kind: shares and rates as percents,
// seconds and meters as whole units, other ratios to two decimals.
function metricValue(name, v) {
  if (v === null || v === undefined) return "n/a";
  const whole = n => Math.round(n).toLocaleString("en-US");
  if (/_(share|rate)(_|$)/.test(name)) return `${(100 * v).toFixed(1)}%`;
  const stat = "(_(mean|median|p90|max))?$";
  if (new RegExp("_seconds" + stat).test(name)) return `${whole(v)} s`;
  if (new RegExp("_meters" + stat).test(name)) return `${whole(v)} m`;
  if (Number.isInteger(v)) return whole(v);
  return v.toFixed(2);
}
function metricTable(metrics) {
  const row = m => {
    const alert = m.name === "plan_rejected_count" && m.value > 0 ? " alert" : "";
    return `<tr><td><a href="${m.definition_url}" target="_blank" title="${escapeHTML(m.name)}: see definition">${escapeHTML(label(m.name))}</a></td><td class="number${alert}" title="${escapeHTML(String(m.value ?? ""))}">${metricValue(m.name, m.value)}</td></tr>`;
  };
  // Utilization mixes time and distance shares; give each its own heading.
  const parts = [["Share of time", x => x.name.endsWith("_time_share")], ["Share of distance", x => x.name.endsWith("_distance_share")]];
  if (metrics.some(parts[0][1])) {
    return parts.map(([title, test]) => `<h3>${title}</h3><table><tr><th>Metric</th><th>Value</th></tr>${metrics.filter(test).map(row).join("")}</table>`).join("");
  }
  return `<table><tr><th>Metric</th><th>Value</th></tr>${metrics.map(row).join("")}</table>`;
}

// ---------- Icons ----------
// Original inline SVGs drawn for this project (tooling spec "Map icons").
const icons = {
  origin: () => `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <ellipse cx="14" cy="34" rx="7" ry="1.6" fill="#000" opacity=".25"/>
    <circle cx="12" cy="7" r="4" fill="#1e66d0" stroke="#fff" stroke-width="1.2"/>
    <path d="M7 13h10l-1 10h-1.5l-.8 10h-2.6l-.6-8-.6 8H7.3l-.8-10H5z" fill="#1e66d0" stroke="#fff" stroke-width="1.2" stroke-linejoin="round"/>
    <path d="M16.5 14.5 22 6.5" stroke="#1e66d0" stroke-width="3" stroke-linecap="round"/>
    <circle cx="22.6" cy="5.4" r="2" fill="#f2c9a0" stroke="#1e66d0" stroke-width="1"/>
    <path d="M7.5 14.5 4.5 21" stroke="#1e66d0" stroke-width="3" stroke-linecap="round"/></svg>`,
  unserved: () => `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <ellipse cx="14" cy="34" rx="5" ry="1.4" fill="#000" opacity=".25"/>
    <path d="M14 18v15" stroke="#b00020" stroke-width="3"/>
    <path d="M14 2 26 14 14 26 2 14Z" fill="#b00020" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/>
    <path d="m10 10 8 8m0-8-8 8" stroke="#fff" stroke-width="2.5" stroke-linecap="round"/></svg>`,
  destination: () => `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <ellipse cx="6" cy="34" rx="5" ry="1.4" fill="#000" opacity=".25"/>
    <rect x="4.5" y="2" width="2.6" height="32" rx="1" fill="#333"/>
    <g transform="translate(7 3)"><rect width="18" height="13.5" fill="#fff" stroke="#222" stroke-width="1"/>
    ${[0, 1, 2].map(row => [0, 1, 2, 3].map(col => (row + col) % 2 ? "" : `<rect x="${col * 4.5}" y="${row * 4.5}" width="4.5" height="4.5" fill="#222"/>`).join("")).join("")}</g></svg>`,
  // A pin with a down arrow: the dropoff a car with riders aboard is heading to before it reaches a new pickup.
  current_dropoff: () => `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <ellipse cx="14" cy="34" rx="5" ry="1.4" fill="#000" opacity=".25"/>
    <path d="M14 33C8 24 3.5 19.5 3.5 13.5a10.5 10.5 0 0 1 21 0C24.5 19.5 20 24 14 33z" fill="#f08c00" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/>
    <circle cx="14" cy="13.5" r="6.2" fill="#fff"/>
    <path d="M14 8.5v7M10.6 12.8 14 16.4l3.4-3.6" fill="none" stroke="#b35c00" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  car: (color = "#1e66d0") => `<svg xmlns="http://www.w3.org/2000/svg" width="22" height="34" viewBox="0 0 22 34">
    <rect x="2" y="2" width="18" height="30" rx="6" fill="${color}" stroke="#fff" stroke-width="1.5"/>
    <path d="M5 10q6-4 12 0l-1 5H6z" fill="#cfe3ff" stroke="#123" stroke-width=".6"/>
    <path d="M6 24h10l1 4q-6 2-12 0z" fill="#cfe3ff" stroke="#123" stroke-width=".6"/>
    <rect x="4" y="2.8" width="4" height="2" rx="1" fill="#fff6b0"/><rect x="14" y="2.8" width="4" height="2" rx="1" fill="#fff6b0"/>
    <rect x="4.5" y="29.4" width="3.5" height="1.6" rx=".8" fill="#ff5a5a"/><rect x="14" y="29.4" width="3.5" height="1.6" rx=".8" fill="#ff5a5a"/></svg>`,
};
const iconAnchors = { origin: [14, 34], unserved: [14, 34], destination: [6, 34], current_dropoff: [14, 34], car: [11, 17] };
const svgURL = svg => "data:image/svg+xml;charset=UTF-8," + encodeURIComponent(svg);
function carColor(state, riders) { return state === "on_trip" && riders >= 2 ? "#17602f" : stateColors[state] || "#444"; }
// Equirectangular meters, used to ignore tiny polyline jogs when pointing the car.
function planarMeters(a, b) {
  const metersPerDegree = 111319.49;
  const x = (b.lng - a.lng) * Math.cos((a.lat + b.lat) / 2 * Math.PI / 180) * metersPerDegree;
  const y = (b.lat - a.lat) * metersPerDegree;
  return Math.hypot(x, y);
}
// Pieces shorter than this (encoded-polyline noise, mid-block jogs) are not a reliable heading.
const minHeadingMeters = 8;
// Cumulative piece lengths along a polyline, cached per path array so playback
// interpolates thousands of cars per frame without reallocating arrays.
const pathMetricsCache = new WeakMap();
function pathMetrics(points) {
  let cached = pathMetricsCache.get(points);
  if (cached) return cached;
  const n = Math.max(0, points.length - 1);
  const lengths = new Float64Array(n);
  const cum = new Float64Array(n);
  let total = 0;
  for (let i = 0; i < n; i++) {
    const m = planarMeters(points[i], points[i + 1]);
    lengths[i] = m;
    total += m;
    cum[i] = total;
  }
  cached = { lengths, cum, total };
  pathMetricsCache.set(points, cached);
  return cached;
}
function findPieceIndex(cum, lengths, target) {
  let lo = 0, hi = cum.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  while (lo < lengths.length - 1 && lengths[lo] === 0) lo++;
  return lo;
}
// The point at fraction f of a path's length, and the piece it lies on.
function alongPath(points, f) {
  if (!points || points.length < 2) return [points?.[0] || { lat: 0, lng: 0 }, points?.[0], points?.[0]];
  if (points.length === 2) {
    const a = points[0], b = points[1];
    return [{ lat: a.lat + (b.lat - a.lat) * f, lng: a.lng + (b.lng - a.lng) * f }, a, b];
  }
  const { lengths, cum, total } = pathMetrics(points);
  if (total > 0) {
    const target = Math.max(0, Math.min(1, f)) * total;
    const i = findPieceIndex(cum, lengths, target);
    const a = points[i], b = points[i + 1];
    const prev = i > 0 ? cum[i - 1] : 0;
    const g = lengths[i] > 0 ? Math.min(1, Math.max(0, (target - prev) / lengths[i])) : 0;
    return [{ lat: a.lat + (b.lat - a.lat) * g, lng: a.lng + (b.lng - a.lng) * g }, a, b];
  }
  const a = points[0], b = points[points.length - 1];
  return [{ lat: a.lat + (b.lat - a.lat) * f, lng: a.lng + (b.lng - a.lng) * f }, a, b];
}
// The point reached after fraction f of a path's road time, using the road
// time of each edge (path_seconds), and the piece it lies on.
function alongPathByTime(points, seconds, f) {
  if (!points || points.length < 2 || !seconds || seconds.length !== points.length - 1) return alongPath(points, f);
  let total = 0;
  for (const v of seconds) total += v;
  if (!(total > 0)) return alongPath(points, f);
  const target = Math.max(0, Math.min(1, f)) * total;
  let before = 0;
  for (let i = 0; i < seconds.length; i++) {
    if (target <= before + seconds[i] || i === seconds.length - 1) {
      const a = points[i], b = points[i + 1];
      const g = seconds[i] > 0 ? Math.min(1, Math.max(0, (target - before) / seconds[i])) : (target <= before ? 0 : 1);
      return [{ lat: a.lat + (b.lat - a.lat) * g, lng: a.lng + (b.lng - a.lng) * g }, a, b];
    }
    before += seconds[i];
  }
  return [points[points.length - 1], points[points.length - 2], points[points.length - 1]];
}
function pointAlongSegment(seg, f) {
  const path = seg.path || [seg.from, seg.to];
  return seg.path && seg.path_seconds ? alongPathByTime(path, seg.path_seconds, f) : alongPath(path, f);
}

// Heading in degrees clockwise from north. Null if from and to are the same point.
function heading(from, to) {
  if (!from || !to || planarMeters(from, to) < 1e-3) return null;
  const dx = (to.lng - from.lng) * Math.cos(from.lat * Math.PI / 180), dy = to.lat - from.lat;
  return Math.atan2(dx, dy) * 180 / Math.PI;
}
// Bearing of the route polyline piece the car is on at fraction f. Short jogs are
// skipped by walking forward (then back) along the path until the span is long
// enough to be a real road segment. Null if the car is stationary; the caller
// keeps the previous heading.
function pathHeading(points, f) {
  if (!points || points.length < 2) return null;
  const { lengths, cum, total } = pathMetrics(points);
  if (total < minHeadingMeters) return null;
  const target = Math.max(0, Math.min(1, f)) * total;
  const i = findPieceIndex(cum, lengths, target);
  const here = points[i], next = points[i + 1];
  const prev = i > 0 ? cum[i - 1] : 0;
  const g = lengths[i] > 0 ? Math.min(1, Math.max(0, (target - prev) / lengths[i])) : 0;
  const at = { lat: here.lat + (next.lat - here.lat) * g, lng: here.lng + (next.lng - here.lng) * g };
  if (lengths[i] >= minHeadingMeters) return heading(here, next);
  let acc = lengths[i] * (1 - g), end = next;
  for (let j = i + 1; j < lengths.length && acc < minHeadingMeters; j++) {
    acc += lengths[j];
    end = points[j + 1];
  }
  if (acc >= minHeadingMeters) return heading(at, end);
  acc = lengths[i] * g;
  let start = here;
  for (let j = i - 1; j >= 0 && acc < minHeadingMeters; j--) {
    acc += lengths[j];
    start = points[j];
  }
  return acc >= minHeadingMeters ? heading(start, at) : null;
}
// Playback icons face the way the car is seen to move: the bearing from the most
// recent earlier drawn position at least minHeadingMeters away to where it is
// drawn now, so the icon follows the drawn motion through corners, leg changes
// and coarse frame steps. The trail restarts wherever the car stops (a pickup or
// dropoff dwell, idle); until it is minHeadingMeters from the stop the car faces
// along its new route, otherwise a car that has moved less keeps its heading. A
// car that has just appeared, or one seen after the playhead moved back or jumped
// ahead more than maxTrackSeconds, starts from its route segment's bearing.
const maxTrackSeconds = 120, maxTrackPoints = 30;
function trackHeading(track, point, now, path, f, stopped) {
  if (!track.points || now < track.at || now - track.at > maxTrackSeconds) {
    track.points = [];
    track.heading = pathHeading(path, f) ?? track.heading ?? 0;
  }
  const i = track.points.findLastIndex(q => planarMeters(q, point) >= minHeadingMeters);
  if (i >= 0) {
    track.heading = heading(track.points[i], point);
    track.leaving = false;
  } else if (track.leaving && !stopped) {
    track.heading = pathHeading(path, f) ?? track.heading;
  }
  if (stopped) { track.points = []; track.leaving = true; }
  // Keep positions at least a meter apart, so slow playback still spans minHeadingMeters.
  const last = track.points[track.points.length - 1];
  if (!last || planarMeters(last, point) >= 1) track.points.push(point);
  if (track.points.length > maxTrackPoints) track.points.shift();
  track.at = now;
  return track.heading;
}
function iconElement(kind, { color, rotation = 0 } = {}) {
  const div = document.createElement("div");
  div.className = `rhs-icon rhs-icon-${kind}`;
  div.innerHTML = kind === "car" ? icons.car(color) : icons[kind]();
  if (kind === "car") div.firstElementChild.style.transform = `rotate(${rotation}deg)`;
  return div;
}
// classic markers can't rotate an image, so the car SVG is rotated inside itself.
function rotatedCarSVG(color, rotation) {
  return icons.car(color).replace('viewBox="0 0 22 34">', `width="34" height="34" viewBox="-6 0 34 34"><g transform="rotate(${rotation} 11 17)">`).replace(/<\/svg>$/, "</g></svg>")
    .replace('width="22" height="34" ', "");
}

// ---------- Maps ----------
let mapsReady = null;
function loadMaps() {
  if (!config.maps_enabled) return Promise.resolve(false);
  if (!mapsReady) {
    mapsReady = new Promise(resolve => {
      window.__rhsMapsLoaded = () => resolve(true);
      const script = document.createElement("script");
      const libraries = config.google_maps_map_id ? "&libraries=marker" : "";
      script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(config.google_maps_api_key)}&v=weekly${libraries}&callback=__rhsMapsLoaded`;
      script.async = true;
      script.onerror = () => resolve(false);
      document.head.appendChild(script);
    });
  }
  return mapsReady;
}
async function makeMap(element) {
  if (!(await loadMaps())) {
    element.classList.add("map-notice");
    element.textContent = window.RHS_MAPS_NOTICE || "Maps are disabled: set GOOGLE_MAPS_API_KEY or [viewer] google_maps_api_key in viewer.toml.";
    return null;
  }
  // Hide Google's own POI and transit pins: they look like our icons (the purple
  // "Painted Ladies" attraction pin sits right on a pickup in the SF fixtures).
  const options = { zoom: 13, center: { lat: 37.78, lng: -122.42 }, clickableIcons: false };
  if (!config.google_maps_map_id) options.styles = [
    { featureType: "poi", elementType: "labels.icon", stylers: [{ visibility: "off" }] },
    { featureType: "transit", elementType: "labels.icon", stylers: [{ visibility: "off" }] }];
  if (config.google_maps_map_id) options.mapId = config.google_maps_map_id;
  const map = new google.maps.Map(element, options);
  map.__bounds = new google.maps.LatLngBounds();
  return map;
}
function drawLine(map, points, color, { dashed = false, weight = 4, opacity = 0.9, arrows = true } = {}) {
  if (!map || !points || points.length < 2) return null;
  const path = points.map(p => ({ lat: p.lat, lng: p.lng }));
  path.forEach(p => map.__bounds.extend(p));
  // Dashed lines hide the stroke and draw dashes as icons; arrows are a second
  // icon layer with their own opacity, so they show on solid and dashed lines.
  const arrow = { icon: { path: google.maps.SymbolPath.FORWARD_CLOSED_ARROW, scale: Math.max(2, weight * 0.6), strokeColor: color,
    strokeOpacity: 1, fillColor: color, fillOpacity: 1 }, offset: "40px", repeat: "120px" };
  const line = { path, strokeColor: color, strokeOpacity: dashed ? 0 : opacity, strokeWeight: weight, map, icons: arrows ? [arrow] : [] };
  if (dashed) line.icons.unshift({ icon: { path: "M 0,-1 0,1", strokeOpacity: 1, scale: 3, strokeColor: color }, offset: "0", repeat: "12px" });
  return new google.maps.Polyline(line);
}
let infoWindow = null;
// addIcon places one of the project icons; opts: { color, rotation, info, title }.
function addIcon(map, point, kind, { color, rotation = 0, info, title = "", extend = true } = {}) {
  if (!map || !point) return null;
  const position = { lat: point.lat, lng: point.lng };
  if (extend) map.__bounds.extend(position);
  let marker;
  if (config.google_maps_map_id && google.maps.marker) {
    const content = iconElement(kind, { color, rotation });
    if (kind === "car") content.style.transform = "translateY(50%)"; // anchor at center, not bottom
    marker = new google.maps.marker.AdvancedMarkerElement({ map, position, title, content, gmpClickable: !!info });
    marker.__kind = "advanced";
  } else {
    marker = new google.maps.Marker({ map, position, title, icon: iconFor(kind, color, rotation) });
    marker.__icon = iconKey(color, rotation);
  }
  marker.__info = info;
  bindInfo(map, marker, info);
  return marker;
}
// A classic marker loads each new icon image asynchronously, and a setIcon that
// arrives before the previous image has loaded replaces it. Playback moves cars
// every animation frame, so setting a fresh, slightly different rotation each
// frame kept the drawn icon frozen at an old heading while the car drove on.
// Rotations are rounded to iconStepDegrees and the icon is set only when that
// rounded rotation or the color changes.
const iconStepDegrees = 5;
const roundRotation = rotation => ((Math.round(rotation / iconStepDegrees) * iconStepDegrees) % 360 + 360) % 360;
const iconKey = (color, rotation) => `${color} ${roundRotation(rotation)}`;
function iconFor(kind, color, rotation) {
  if (kind === "car") return { url: svgURL(rotatedCarSVG(color, roundRotation(rotation))), scaledSize: new google.maps.Size(34, 34), anchor: new google.maps.Point(17, 17) };
  const [x, y] = iconAnchors[kind];
  return { url: svgURL(icons[kind]()), scaledSize: new google.maps.Size(28, 36), anchor: new google.maps.Point(x, y) };
}
function moveIcon(marker, point, color, rotation) {
  if (marker.__kind === "advanced") {
    marker.position = point;
    marker.content.innerHTML = icons.car(color);
    marker.content.firstElementChild.style.transform = `rotate(${rotation}deg)`;
  } else {
    marker.setPosition(point);
    const key = iconKey(color, rotation);
    if (marker.__icon !== key) { marker.__icon = key; marker.setIcon(iconFor("car", color, rotation)); }
  }
}
function removeIcon(marker) { if (marker.__kind === "advanced") marker.map = null; else marker.setMap(null); }
function bindInfo(map, marker, info) {
  if (!info) return;
  marker.addListener("click", () => {
    if (!infoWindow) infoWindow = new google.maps.InfoWindow();
    infoWindow.setContent(typeof marker.__info === "function" ? marker.__info() : marker.__info);
    infoWindow.open({ anchor: marker, map });
  });
}
function fit(map) { if (map && !map.__bounds.isEmpty()) map.fitBounds(map.__bounds); }

// ---------- Paged tables ----------
async function pagedTable(container, endpoint, columns, renderCell, params) {
  params = { page: 1, ...params };
  async function load() {
    const query = new URLSearchParams(Object.entries(params).filter(([k, v]) => k !== "headers" && v !== "" && v !== undefined));
    const data = await api(`${endpoint}?${query}`);
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    container.innerHTML = `<div class="pager">${data.total} rows · page ${data.page}/${pages}
      <button ${data.page <= 1 ? "disabled" : ""} data-page="${data.page - 1}">Prev</button>
      <button ${data.page >= pages ? "disabled" : ""} data-page="${data.page + 1}">Next</button></div>
      <table><tr>${columns.map(c => `<th class="sortable" data-sort="${c}" title="${c}">${escapeHTML((params.headers || {})[c] || label(c))}${params.sort === c ? (params.order === "desc" ? " ▼" : " ▲") : ""}</th>`).join("")}</tr>
      ${data.rows.map(row => `<tr>${columns.map(c => renderCell(row, c)).join("")}</tr>`).join("")}</table>`;
    container.querySelectorAll("button[data-page]").forEach(b => b.onclick = () => { params.page = Number(b.dataset.page); load(); });
    container.querySelectorAll("th[data-sort]").forEach(th => th.onclick = () => {
      params.order = params.sort === th.dataset.sort && params.order !== "desc" ? "desc" : "asc";
      params.sort = th.dataset.sort; params.page = 1; load();
    });
  }
  await load();
}
function rowCell(row, column) {
  const v = row[column];
  if (column === "request_id") return `<td>${tripLink(v)}</td>`;
  if (column === "supply_id") return `<td>${supplyLink(v)}</td>`;
  if (isTimeField(column)) return `<td class="number">${offset(v, "compact")}</td>`;
  return `<td class="${/^-?[\d.]+$/.test(v) ? "number" : ""}">${escapeHTML(v)}</td>`;
}

// ---------- Views ----------
// The trips list shows run A only, so only run A's types link to it.
function ridepoolBreakdownTable(types, { linked = true } = {}) {
  return `<table><tr><th>Ridepool Type</th><th>Count</th><th>Share</th></tr>${types.map(r =>
    `<tr><td>${linked ? `<a href="/trips?ridepool_type=${encodeURIComponent(r.ridepool_type)}">${escapeHTML(r.ridepool_type)}</a>` : escapeHTML(r.ridepool_type)}</td><td class="number">${r.count}</td><td class="number">${fmt(r.share)}</td></tr>`).join("")}</table>`;
}
async function dashboardView() {
  const d = await api("/api/dashboard");
  const m = Object.fromEntries(d.metrics.map(x => [x.name, x.value]));
  const groups = [...new Set(d.metrics.map(x => x.group))];
  const lastPoint = d.timeline[d.timeline.length - 1];
  const kpi = (title, value, hint) => `<div class="kpi" title="${escapeHTML(hint)}"><div class="kpi-value">${value}</div><div class="kpi-label">${title}</div></div>`;
  const req = d.requests || { total: 0, completed: 0, canceled: 0 };
  const pct = (n, total) => total ? ` <small>${(100 * n / total).toFixed(1)}%</small>` : "";
  app.innerHTML = `<h1>Dashboard</h1>
    <div class="kpis">
      ${kpi("Completed", `${req.completed.toLocaleString("en-US")}${pct(req.completed, req.total)}`, `Completed of ${req.total} requests`)}
      ${kpi("Canceled", `${req.canceled.toLocaleString("en-US")}${pct(req.canceled, req.total)}`, `Canceled of ${req.total} requests`)}
      ${config && config.unserved_requests ? kpi("Unserved", `${config.unserved_requests.toLocaleString("en-US")}${pct(config.unserved_requests, req.total)}`, `Unserved of ${req.total} requests`) : ""}
      ${kpi("Median wait", metricValue("wait_seconds_median", m.wait_seconds_median), "Median request-to-pickup time of picked-up riders")}
      ${kpi("P90 wait", metricValue("wait_seconds_p90", m.wait_seconds_p90), "90th percentile request-to-pickup time")}
      ${kpi("Fleet utilization", metricValue("on_trip_time_share", m.on_trip_time_share), "Share of online car time with a rider aboard")}
    </div>
    <div class="pies">
      ${pieHTML("Supply time share", [["on_trip_time_share", stateColors.on_trip], ["en_route_time_share", stateColors.en_route], ["idle_time_share", stateColors.idle]].map(([key, color]) => ({ key, color, value: m[key] })))}
      ${pieHTML("Supply distance share", [["on_trip_distance_share", stateColors.on_trip], ["en_route_distance_share", stateColors.en_route], ["idle_distance_share", stateColors.idle]].map(([key, color]) => ({ key, color, value: m[key] })))}
    </div>
    <div class="grid">${groups.map(g => `<section><h2>${escapeHTML(label(g))}</h2>${metricTable(d.metrics.filter(x => x.group === g))}</section>`).join("")}</div>
    <h2>Distributions</h2><div class="grid">${Object.entries(d.distributions).map(([name, buckets]) =>
      `<section><strong>${labelHTML(name)}</strong>${histogramHTML(buckets)}</section>`).join("")}</div>
    <h2>Ridepool Type Breakdown</h2>${ridepoolBreakdownTable(d.ridepool_types)}
    <h2>Requests and Supply over Time (60 s buckets)</h2><table><tr><th>Time</th><th>Open Requests</th><th>Cars by State</th></tr>${d.timeline.map(p =>
      `<tr><td>${offset(p.at, "compact")}</td><td class="number">${p.open_requests}</td><td>${Object.entries(p.cars_by_state).map(([s, n]) => `${label(s)}: ${n}`).join(", ")}</td></tr>`).join("")}</table>
    ${lastPoint ? "" : "<p>No timeline.</p>"}`;
}

async function tripsView(query) {
  app.innerHTML = `<h1>Trips</h1>
    <form id="filters">status <input name="status" value="${escapeHTML(query.get("status") || "")}">
    ridepool_type <input name="ridepool_type" value="${escapeHTML(query.get("ridepool_type") || "")}">
    cancel_reason <input name="cancel_reason" value="${escapeHTML(query.get("cancel_reason") || "")}">
    <button>Filter</button></form><div id="table"></div>`;
  document.getElementById("filters").onsubmit = e => {
    e.preventDefault();
    const params = new URLSearchParams([...new FormData(e.target)].filter(([, v]) => v));
    navigate(`/trips?${params}`);
  };
  const columns = ["request_id", "status", "supply_id", "ridepool_type", "requested_at", "pickup_at", "dropoff_at", "wait_seconds",
    "trip_distance_meters", "detour_ratio", "max_co_riders", "reassign_count", "cancel_reason"];
  await pagedTable(document.getElementById("table"), "/api/trips", columns, rowCell,
    { status: query.get("status") || "", ridepool_type: query.get("ridepool_type") || "", cancel_reason: query.get("cancel_reason") || "" });
}

const legendIcon = kind => `<img alt="" src="${svgURL(icons[kind]())}" height="18">`;
function tripLegend(v) {
  const entry = (kind, text, hint) => `<span title="${escapeHTML(hint)}">${legendIcon(kind)} ${escapeHTML(text)}</span>`;
  return [entry("origin", "Pickup", "Where this rider is picked up"), entry("destination", "Dropoff", "Where this rider is dropped off"),
    ...(v.current_dropoffs.length ? [entry("current_dropoff", "Current dropoff",
      "A dropoff the assigned car was already heading to, for a rider aboard, before it goes to this rider's pickup (driver assignment queueing)")] : [])].join(" ");
}
function tripSection(v, mapID) {
  const t = v.trip;
  // Each heading shares a <section> with its table, so the grid lays them out as one cell.
  const group = (title, fields) => `<section><h2>${title}</h2><table>${fields.map(f =>
    `<tr><td>${labelHTML(f)}</td><td class="number">${f === "supply_id" ? supplyLink(t[f]) : isTimeField(f) ? offset(t[f]) : fmt(t[f])}</td></tr>`).join("")}</table></section>`;
  return `<h1>${escapeHTML(t.request_id)} <small>${escapeHTML(t.status)}</small> ${v.shared ? '<span class="badge">shared</span>' : ""}</h1>
    <div id="${mapID}" class="map"></div>
    <div class="trip-legend">${tripLegend(v)}</div>
    <p>Ridepool: ${v.ridepool.map(tok => `<span class="token" title="${escapeHTML(tok.request_id)}">${tok.token} ${tok.link ? `<a href="${tok.link}">${escapeHTML(tok.request_id)}</a>` : "(this trip)"}</span>`).join("") || "none"}</p>
    <p>${v.supply_link ? `<a href="${v.supply_link}">Supply view at assignment</a>` : "No car assigned"}
      ${v.earlier_supply_ids.length ? ` · Earlier cars: ${v.earlier_supply_ids.map(supplyLink).join(", ")}` : ""}
      ${v.compare_link ? ` · <a href="${v.compare_link}">Compare runs</a>` : ""}</p>
    <div class="grid trip-grid">
      ${group("Times", ["requested_at", "first_assigned_at", "assigned_at", "driver_arrived_at", "pickup_at", "dropoff_at", "canceled_at", "wait_seconds", "trip_duration_seconds", "direct_duration_seconds", "eta_at_assignment_seconds"])}
      ${group("Distances", ["trip_distance_meters", "direct_distance_meters", "pickup_distance_meters", "detour_ratio"])}
      ${group("Assignment", ["supply_id", "reassign_count", "ridepool_type", "max_co_riders", "num_requested_seats", "cancel_reason"])}
      <section><h2>Derived</h2><table>${Object.entries(v.derived).map(([k, x]) => `<tr><td>${labelHTML(k)}</td><td class="number">${fmt(x)}</td></tr>`).join("")}</table></section>
    </div>`;
}
async function drawTripMap(v, element) {
  const map = await makeMap(element);
  if (!map) return null;
  drawLine(map, [v.origin, v.destination], "#888", { weight: 1.5, opacity: 0.8, arrows: false });
  v.path.forEach(seg => drawLine(map, seg.points, seg.kind === "on_trip" ? stateColors.on_trip : stateColors.en_route, { dashed: seg.kind === "to_pickup" }));
  if (v.planned_route) drawLine(map, v.planned_route, stateColors.en_route, { dashed: true });
  const t = v.trip;
  const firstLeg = v.path.find(seg => seg.points.length >= 2);
  const assignedHeading = firstLeg ? heading(firstLeg.points[0], firstLeg.points[1]) || 0 : 0;
  addIcon(map, v.car_at_assignment, "car", { color: stateColors.en_route, rotation: assignedHeading, title: "Car at assignment", info: infoHTML(t, "Car assigned", t.assigned_at) });
  addIcon(map, v.car_at_cancellation, "car", { color: stateColors.idle, title: "Car at cancellation", info: infoHTML(t, "Canceled", t.canceled_at) });
  addIcon(map, v.origin, "origin", { title: "Pickup", info: infoHTML(t, "Pickup", t.pickup_at || t.driver_arrived_at) });
  addIcon(map, v.destination, "destination", { title: "Dropoff", info: infoHTML(t, "Dropoff", t.dropoff_at) });
  v.current_dropoffs.forEach(stop => addIcon(map, stop, "current_dropoff", { title: `Current dropoff of ${stop.request_id}`,
    info: `<div class="info"><strong>Current dropoff</strong><br>Rider ${tripLink(stop.request_id)} is aboard; the car goes here before this rider's pickup.<br>Planned ${offset(stop.eta_at)}</div>` }));
  fit(map);
  return map;
}
async function tripView(id) {
  const v = await api(`/api/trips/${encodeURIComponent(id)}`);
  app.innerHTML = tripSection(v, "trip-map");
  await drawTripMap(v, document.getElementById("trip-map"));
}

async function supplyListView() {
  app.innerHTML = `<h1>Supply</h1><div id="table"></div>`;
  const columns = ["supply_id", "online_at", "offline_at", "online_seconds", "idle_seconds", "en_route_seconds", "on_trip_seconds",
    "idle_meters", "en_route_meters", "on_trip_meters", "total_meters", "requests_served", "utilization", "deadhead_ratio"];
  await pagedTable(document.getElementById("table"), "/api/supply", columns, rowCell, {});
}

async function supplyView(id, query) {
  const at = query.get("at");
  const v = await api(`/api/supply/${encodeURIComponent(id)}${at ? `?at=${encodeURIComponent(at)}` : ""}`);
  const s = v.summary;
  const total = v.states.reduce((n, x) => n + (x.end_at - x.start_at), 0) || 1;
  app.innerHTML = `<h1>${escapeHTML(s.supply_id)}</h1><div id="supply-map" class="map"></div>
    <div class="stacked">${v.states.map(x => `<span class="state-${x.state}" style="width:${((x.end_at - x.start_at) / total) * 100}%" title="${x.state} ${x.end_at - x.start_at}s">${x.state}</span>`).join("")}</div>
    <div class="grid"><section><h2>Stats</h2><table>${Object.entries({ ...s, online_seconds: v.online_seconds, total_meters: v.total_meters,
      max_riders_aboard: v.max_riders_aboard, plan_rejected_count: v.plan_rejected_count }).filter(([k]) => k !== "full_polyline")
      .map(([k, x]) => `<tr><td>${labelHTML(k)}</td><td class="number">${isTimeField(k) ? offset(x) : fmt(x)}</td></tr>`).join("")}</table></section>
    <section><h2>Trips</h2><table><tr><th>Request</th><th>Status</th><th>Ridepool Type</th><th></th></tr>${v.trips.map(t =>
      `<tr><td>${tripLink(t.request_id)}</td><td>${escapeHTML(t.status)}</td><td>${escapeHTML(t.ridepool_type)}</td><td>${t.reassigned_away ? "reassigned away" : ""}</td></tr>`).join("")}</table></section></div>
    <h2>Timeline</h2><table id="timeline"><tr><th>Time</th><th>Action</th><th>State After</th><th>Request</th><th>Seats in Use</th><th>Odometer (m)</th></tr>
    ${v.events.map((e, i) => `<tr data-index="${i}" data-at="${e.row.at}" data-request="${escapeHTML(e.row.request_id)}"><td>${offset(e.row.at, "compact")}</td><td>${e.plan ? `<details><summary>${e.row.action}</summary>${e.plan.map(p => `${escapeHTML(p.request_id)}.${p.type} eta ${offset(p.eta_at, "compact")}`).join("<br>")}</details>` : e.row.action}</td>
      <td>${escapeHTML(label(e.row.state_after))}</td><td>${tripLink(e.row.request_id)}</td><td class="number">${e.row.seats_in_use}</td><td class="number">${e.row.odometer_meters}</td></tr>`).join("")}</table>`;
  if (at) {
    const rows = [...document.querySelectorAll("#timeline tr[data-at]")];
    const row = rows.find(r => Number(r.dataset.at) >= Number(at)) || rows[rows.length - 1];
    if (row) { row.classList.add("highlight"); row.scrollIntoView({ block: "center" }); }
  }
  const map = await makeMap(document.getElementById("supply-map"));
  if (!map) return;
  v.segments.forEach(seg => drawLine(map, seg.points, seg.state === "on_trip" && seg.riders_aboard >= 2 ? "#17602f" : stateColors[seg.state] || "#444"));
  v.events.forEach(e => { if (e.planned_route) drawLine(map, e.planned_route, "#555", { dashed: true, weight: 2 }); });
  const tripsByID = Object.fromEntries(v.trips.map(t => [t.request_id, t.trip]));
  v.events.forEach((e, i) => {
    if (e.row.action !== "pickup" && e.row.action !== "dropoff") return;
    const marker = addIcon(map, { lat: Number(e.row.lat), lng: Number(e.row.lng) }, e.row.action === "pickup" ? "origin" : "destination",
      { title: e.row.request_id, info: infoHTML(tripsByID[e.row.request_id], e.row.action === "pickup" ? "Pickup" : "Dropoff", e.row.at) });
    const row = document.querySelector(`#timeline tr[data-index="${i}"]`);
    if (marker && row) {
      marker.addListener("mouseover", () => row.classList.add("highlight"));
      marker.addListener("mouseout", () => row.classList.remove("highlight"));
    }
  });
  if (v.position_at) {
    // state and heading from the segment containing ?at=
    const span = v.states.find(x => x.start_at <= Number(at) && Number(at) < x.end_at);
    let rotation = 0;
    const later = v.events.find(e => Number(e.row.at) > Number(at));
    if (later) rotation = heading(v.position_at, { lat: Number(later.row.lat), lng: Number(later.row.lng) }) ?? 0;
    addIcon(map, v.position_at, "car", { color: stateColors[span ? span.state : "idle"], rotation, title: `Car at ${timeText(at)}` });
  }
  fit(map);
}

async function compareView() {
  const c = await api("/api/compare");
  const verdictClass = v => v === "better" ? "better" : v === "worse" ? "worse" : "";
  app.innerHTML = `<h1>Run comparison</h1>
    ${c.paired ? '<div class="banner ok"><strong>Paired:</strong> identical requests and supply</div>'
      : '<div class="banner bad"><strong>Not paired:</strong> requests or supply differ, so per-trip comparison is off.</div>'}
    ${c.version_mismatch ? `<div class="banner warn">simulator_version differs: ${escapeHTML(c.metadata_a.simulator_version)} vs ${escapeHTML(c.metadata_b.simulator_version)}</div>` : ""}
    ${c.settings_differ ? `<h2>Settings Diff</h2><table><tr><th>Setting</th><th>${escapeHTML(runName("a"))}</th><th>${escapeHTML(runName("b"))}</th></tr>${c.settings_diff.map(d =>
      `<tr><td>${labelHTML(d.name)}</td><td>${escapeHTML(d.a)}</td><td>${escapeHTML(d.b)}</td></tr>`).join("")}</table>` : "<p>Settings are identical.</p>"}
    <h2>Aggregate metrics</h2><table><tr><th>Metric</th><th>${escapeHTML(runName("a"))}</th><th>${escapeHTML(runName("b"))}</th><th>Delta</th><th>Percent Delta</th></tr>${c.metrics.map(m =>
      `<tr><td><a href="${m.definition_url}" target="_blank" title="${escapeHTML(m.name)}: see definition">${escapeHTML(label(m.name))}</a></td><td class="number">${fmt(m.a)}</td><td class="number">${fmt(m.b)}</td>
       <td class="number ${verdictClass(m.verdict)}">${fmt(m.delta)}</td><td class="number ${verdictClass(m.verdict)}">${m.percent_delta === null ? "n/a" : m.percent_delta.toFixed(1) + "%"}</td></tr>`).join("")}</table>
    <h2>Distributions <small>(${escapeHTML(runName("a"))} blue, ${escapeHTML(runName("b"))} orange)</small></h2><div class="grid">${Object.entries(c.distributions).map(([name, d]) =>
      `<section><strong>${labelHTML(name)}</strong>${histogramHTML(d.a, d.b)}</section>`).join("")}</div>
    <h2>Ridepool Type Breakdown</h2><div class="side-by-side"><section><strong>${escapeHTML(runHeading("a"))}</strong>${ridepoolBreakdownTable(c.ridepool_types.a)}</section>
      <section><strong>${escapeHTML(runHeading("b"))}</strong>${ridepoolBreakdownTable(c.ridepool_types.b, { linked: false })}</section></div>
    <h2>Fleet</h2><table><tr><th>Car</th><th>Utilization ${escapeHTML(runName("a"))}</th><th>${escapeHTML(runName("b"))}</th><th>Delta</th><th>Total (m) ${escapeHTML(runName("a"))}</th><th>${escapeHTML(runName("b"))}</th><th>Delta</th></tr>${c.fleet.map(f =>
      `<tr><td>${supplyLink(f.supply_id)}</td><td class="number">${fmt(f.utilization_a)}</td><td class="number">${fmt(f.utilization_b)}</td><td class="number">${fmt(f.utilization_delta)}</td>
       <td class="number">${fmt(f.total_meters_a)}</td><td class="number">${fmt(f.total_meters_b)}</td><td class="number">${fmt(f.total_meters_delta)}</td></tr>`).join("")}</table>
    ${c.paired ? `<h2>Paired trips</h2><label><input type="checkbox" id="changed"> only trips whose status changed</label><div id="paired"></div>` : ""}`;
  if (!c.paired) return;
  const columns = ["request_id", "status_a", "status_b", "wait_seconds_delta", "trip_distance_meters_delta", "detour_ratio_delta"];
  const render = (row, column) => column === "request_id" ? `<td><a href="${row.link}">${escapeHTML(row.request_id)}</a></td>` : `<td class="number">${fmt(row[column])}</td>`;
  const headers = { status_a: `Status ${runName("a")}`, status_b: `Status ${runName("b")}` };
  const load = () => pagedTable(document.getElementById("paired"), "/api/compare/trips", columns, render,
    { status_changed: document.getElementById("changed").checked ? "true" : "", headers });
  document.getElementById("changed").onchange = load;
  await load();
}

async function compareTripView(id) {
  const v = await api(`/api/compare/trips/${encodeURIComponent(id)}`);
  app.innerHTML = `<div class="side-by-side"><section><h2>${escapeHTML(runHeading("a"))}</h2>${tripSection(v.a, "map-a")}</section>
    <section><h2>${escapeHTML(runHeading("b"))}</h2>${tripSection(v.b, "map-b")}</section></div>`;
  // The two maps are independent: each one pans and zooms on its own. (They used to
  // copy each other's center and zoom on bounds_changed. That event fires after the
  // fact, so each copy triggered the other map's event and pulled a dragged map back.)
  await Promise.all([drawTripMap(v.a, document.getElementById("map-a")), drawTripMap(v.b, document.getElementById("map-b"))]);
}

// ---------- Playback ----------
let playbackTimer = null, playbackCleanup = null;
const playbackStates = ["idle", "en_route", "on_trip", "repositioning", "going_offline"];
const playbackHints = {
  waiting: "Requests not yet picked up: open, assigned, or with a car on the way",
  riding: "Riders aboard a car. A pooled car carries several, and a going-offline car may still carry one, so this can exceed cars on trip",
  idle: "Online with no plan", en_route: "Driving to a pickup with nobody aboard",
  on_trip: "At least one rider aboard (dark green: two or more)", repositioning: "Empty, driving to a spot its driver chose",
  going_offline: "Finishing its plan before going offline at the end of its shift",
};
const highlightColors = { car: "#d6006f", stop: "#ff9800" };
// decisionHighlightEnd is when the highlight of a matching decision ends: the
// earliest of its request's dropoff, its request's cancellation, and a later
// decision that gives the same request to a different car. Infinity when none
// of these is known. request is the request's playback record (optional).
function decisionHighlightEnd(decision, request, decisions) {
  let end = Infinity;
  if (request) {
    for (const t of [request.dropoff_at, request.canceled_at]) if (t !== undefined && t !== null) end = Math.min(end, t);
  }
  for (const other of decisions) {
    if (other.index > decision.index && other.request_id === decision.request_id && other.supply_id !== decision.supply_id) end = Math.min(end, other.at);
  }
  return end;
}

function playbackLegend() {
  const icon = svg => `<img alt="" src="${svgURL(svg)}" height="18">`;
  return playbackStates.map(s => `<span title="${escapeHTML(playbackHints[s])}"><span class="swatch" style="background:${stateColors[s]}"></span>${escapeHTML(label(s))}</span>`).join(" ") +
    ` <span title="${escapeHTML(playbackHints.on_trip)}"><span class="swatch" style="background:${carColor("on_trip", 2)}"></span>Pooled</span>` +
    ` · <span title="A waiting rider's pickup point">${icon(icons.origin())} Pickup</span> <span title="Where a rider aboard is going">${icon(icons.destination())} Drop-off</span>` +
    (config && config.unserved_requests ? ` <span id="pb-unserved-legend" title="Riders the schedule never serves, over the whole run">${icon(icons.unserved())} Unserved ${config.unserved_requests.toLocaleString("en-US")} in this run</span>` : "") +
    ` · <span title="Shown with Previous and Next decision: the car given the request, and the pickup and dropoff it was assigned">Selected decision: <span class="swatch ring" style="border-color:${highlightColors.car}"></span>car <span class="swatch ring" style="border-color:${highlightColors.stop}"></span>pickup and dropoff,` +
    ` ${icon(icons.current_dropoff())} the dropoff the car is heading to first (driver assignment queueing)</span>`;
}
// Fit the map to where most riders are: the 5th to 95th percentile of all
// pickup and drop-off points, so a few far-out trips don't zoom it out.
function fitActivity(map, data) {
  const points = data.requests.flatMap(r => [r.origin, r.destination]);
  if (points.length === 0) { fit(map); return; }
  const q = (values, f) => { const v = [...values].sort((a, b) => a - b); return v[Math.min(v.length - 1, Math.floor(f * v.length))]; };
  const lats = points.map(p => p.lat), lngs = points.map(p => p.lng);
  map.fitBounds(new google.maps.LatLngBounds({ lat: q(lats, 0.05), lng: q(lngs, 0.05) }, { lat: q(lats, 0.95), lng: q(lngs, 0.95) }));
}
// ---------- Single-canvas playback layer & double-buffered windows ----------
// Playback renders all cars and active request pins on one HTML5 Canvas
// OverlayView instead of thousands of individual Google Maps Markers. Pre-rendered
// offscreen sprites avoid per-frame async SVG image decoding (which made classic
// Markers blink and disappear when hundreds of cars rotated each frame).

const mercX = lng => (lng + 180) / 360;
const mercY = lat => {
  const sin = Math.sin(Math.max(-85.05112878, Math.min(85.05112878, lat)) * Math.PI / 180);
  return 0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI);
};

// Affine Web Mercator -> container pixel projector built from two reference points.
function createMercatorProjector(sw, ne, pSW, pNE) {
  const mx0 = mercX(sw.lng), mx1 = mercX(ne.lng);
  const my0 = mercY(sw.lat), my1 = mercY(ne.lat);
  const dmx = mx1 - mx0, dmy = my1 - my0;
  if (Math.abs(dmx) < 1e-12 || Math.abs(dmy) < 1e-12) return null;
  const sx = (pNE.x - pSW.x) / dmx;
  const sy = (pNE.y - pSW.y) / dmy;
  return {
    x: lng => pSW.x + (mercX(lng) - mx0) * sx,
    y: lat => pSW.y + (mercY(lat) - my0) * sy,
  };
}

// Binary search for a car's segment covering at (with optional previous-segment carry-over).
function findCarSegment(segments, at, now, end) {
  const n = segments.length;
  if (n === 0) return null;
  let lo = 0, hi = n - 1, idx = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (segments[mid].start_at <= at) { idx = mid; lo = mid + 1; }
    else hi = mid - 1;
  }
  if (idx >= 0) {
    const s = segments[idx];
    if (s.start_at <= at && at < s.end_at) return s;
    if (now < end && s.start_at <= now && now <= s.end_at) return s;
    // Carry the last known non-offline state across any brief boundary gap inside the window.
    if (idx + 1 < n && s.state !== "offline") return s;
  }
  return null;
}

// Double-buffered window loader: keeps resolved windows in memory, preloads ahead
// of the playhead, and never blocks an animation frame while the next window loads.
function createWindowBuffer({ start, end, windowSeconds, loadWindow }) {
  const ready = new Map();
  const pending = new Map();
  const windowStart = t => start + Math.floor(Math.max(0, t - start) / windowSeconds) * windowSeconds;

  function preload(from) {
    if (from > end || from < start) return Promise.resolve(null);
    if (ready.has(from)) return Promise.resolve(ready.get(from));
    if (pending.has(from)) return pending.get(from);
    const to = Math.min(from + windowSeconds, end);
    const promise = Promise.resolve(loadWindow(from, to)).then(data => {
      if (data) ready.set(from, data);
      pending.delete(from);
      return data;
    }, err => {
      pending.delete(from);
      throw err;
    });
    pending.set(from, promise);
    return promise;
  }

  function evictAround(t) {
    const cur = windowStart(t);
    for (const key of ready.keys()) {
      if (key < cur - windowSeconds || key > cur + 3 * windowSeconds) ready.delete(key);
    }
  }

  function prefetchAround(t, speed = 60) {
    const cur = windowStart(t);
    preload(cur + windowSeconds).catch(() => {});
    if ((t - cur) >= windowSeconds * 0.5 || speed >= 300) {
      preload(cur + 2 * windowSeconds).catch(() => {});
    }
    evictAround(t);
  }

  return {
    windowStart,
    getReady: t => ready.get(windowStart(t)) || null,
    isPending: t => pending.has(windowStart(t)),
    preload,
    ensure: t => preload(windowStart(t)),
    prefetchAround,
    readyCount: () => ready.size,
  };
}

// Computes one playback frame's car and request lists. When data is null (next
// chunk still loading), carries every car's last known state forward instead of
// dropping markers.
function computePlaybackFrame({ data, now, end, tracks, lastKnownCars, lastRequests }) {
  const at = now >= end ? end - 0.001 : now;
  const byState = Object.fromEntries(playbackStates.map(s => [s, 0]));
  const carsList = [];
  const requestsList = [];
  let open = 0, active = 0, unserved = 0;

  if (!data) {
    for (const entry of lastKnownCars.values()) {
      let lat = entry.lat, lng = entry.lng, rotation = entry.rotation;
      const seg = entry.seg;
      if (seg && seg.start_at <= now && now <= seg.end_at) {
        const f = seg.end_at > seg.start_at ? Math.min(1, Math.max(0, (now - seg.start_at) / (seg.end_at - seg.start_at))) : 0;
        const path = seg.path || [seg.from, seg.to];
        const [p] = pointAlongSegment(seg, f);
        lat = p.lat; lng = p.lng;
        if (!tracks.has(entry.supply_id)) tracks.set(entry.supply_id, {});
        const stopped = path.length <= 2 && planarMeters(path[0], path[path.length - 1]) === 0;
        rotation = trackHeading(tracks.get(entry.supply_id), p, now, path, f, stopped);
        entry.lat = lat; entry.lng = lng; entry.rotation = rotation;
      }
      byState[entry.state] = (byState[entry.state] || 0) + 1;
      carsList.push({ supply_id: entry.supply_id, lat, lng, rotation, color: entry.color, state: entry.state, riders_aboard: entry.riders_aboard });
    }
    for (const req of lastRequests) {
      if (req.kind === "origin") open++;
      else if (req.kind === "unserved") unserved++;
      else active++;
      requestsList.push(req);
    }
    return { carsList, requestsList, byState, open, active, unserved, carried: true };
  }

  const liveCars = new Set();
  for (const car of data.cars) {
    const seg = findCarSegment(car.segments, at, now, end);
    if (!seg) continue;
    const f = seg.end_at > seg.start_at ? Math.min(1, Math.max(0, (now - seg.start_at) / (seg.end_at - seg.start_at))) : 0;
    const path = seg.path || [seg.from, seg.to];
    const [p] = pointAlongSegment(seg, f);
    if (!tracks.has(car.supply_id)) tracks.set(car.supply_id, {});
    const stopped = path.length <= 2 && planarMeters(path[0], path[path.length - 1]) === 0;
    const rotation = trackHeading(tracks.get(car.supply_id), p, now, path, f, stopped);
    const color = carColor(seg.state, seg.riders_aboard);
    byState[seg.state] = (byState[seg.state] || 0) + 1;
    liveCars.add(car.supply_id);
    const item = { supply_id: car.supply_id, lat: p.lat, lng: p.lng, rotation, color, state: seg.state, riders_aboard: seg.riders_aboard };
    carsList.push(item);
    lastKnownCars.set(car.supply_id, { ...item, seg });
  }
  for (const id of tracks.keys()) if (!liveCars.has(id)) tracks.delete(id);
  for (const id of lastKnownCars.keys()) if (!liveCars.has(id)) lastKnownCars.delete(id);

  for (const r of data.requests) {
    const until = r.pickup_at ?? r.canceled_at ?? end;
    let kind = null;
    if (r.requested_at <= at && at < until) {
      if (r.status === "unserved") { kind = "unserved"; unserved++; }
      else { kind = "origin"; open++; }
    }
    else if (r.pickup_at !== undefined && r.pickup_at <= at && at < (r.dropoff_at ?? end)) { kind = "destination"; active++; }
    if (!kind) continue;
    const pt = kind === "destination" ? r.destination : r.origin;
    requestsList.push({ key: `${r.request_id}:${kind}`, kind, lat: pt.lat, lng: pt.lng, request: r });
  }
  return { carsList, requestsList, byState, open, active, unserved, carried: false };
}

// Synchronous offscreen Canvas 2D sprite cache matching icons.car, icons.origin, and icons.destination.
// Car sprites are lazily cached per (color, 5-degree heading) at the display DPR so each
// frame draws thousands of cars with fast axis-aligned blits instead of per-car transforms.
function createPlaybackSprites(dpr) {
  const scale = Math.min(Math.max(1, dpr || 1), 2);
  const baseCarCache = new Map();
  const rotatedCarCache = new Map();

  function makeCanvas(w, h) {
    const c = document.createElement("canvas");
    c.width = Math.round(w * scale);
    c.height = Math.round(h * scale);
    const ctx = c.getContext("2d");
    ctx.scale(scale, scale);
    return { c, ctx };
  }
  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }
  function baseCar(color) {
    let sprite = baseCarCache.get(color);
    if (sprite) return sprite;
    const { c, ctx } = makeCanvas(22, 34);
    roundRect(ctx, 2, 2, 18, 30, 6);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(5, 10);
    ctx.quadraticCurveTo(11, 6, 17, 10);
    ctx.lineTo(16, 15);
    ctx.lineTo(6, 15);
    ctx.closePath();
    ctx.fillStyle = "#cfe3ff";
    ctx.fill();
    ctx.strokeStyle = "#123";
    ctx.lineWidth = 0.6;
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(6, 24);
    ctx.lineTo(16, 24);
    ctx.lineTo(17, 28);
    ctx.quadraticCurveTo(11, 30, 5, 28);
    ctx.closePath();
    ctx.fillStyle = "#cfe3ff";
    ctx.fill();
    ctx.strokeStyle = "#123";
    ctx.lineWidth = 0.6;
    ctx.stroke();
    ctx.fillStyle = "#fff6b0";
    roundRect(ctx, 4, 2.8, 4, 2, 1); ctx.fill();
    roundRect(ctx, 14, 2.8, 4, 2, 1); ctx.fill();
    ctx.fillStyle = "#ff5a5a";
    roundRect(ctx, 4.5, 29.4, 3.5, 1.6, 0.8); ctx.fill();
    roundRect(ctx, 14, 29.4, 3.5, 1.6, 0.8); ctx.fill();
    baseCarCache.set(color, c);
    return c;
  }
  function carSprite(color, rotation) {
    const deg = roundRotation(rotation);
    const key = color + " " + deg;
    let sprite = rotatedCarCache.get(key);
    if (sprite) return sprite;
    const { c, ctx } = makeCanvas(34, 34);
    ctx.translate(17, 17);
    ctx.rotate(deg * Math.PI / 180);
    ctx.drawImage(baseCar(color), -11, -17, 22, 34);
    rotatedCarCache.set(key, c);
    return c;
  }

  // Origin (waiting rider) sprite: 28x36, anchor (14, 34)
  const originSprite = (() => {
    const { c, ctx } = makeCanvas(28, 36);
    ctx.fillStyle = "rgba(0,0,0,0.25)";
    ctx.beginPath(); ctx.ellipse(14, 34, 7, 1.6, 0, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#1e66d0"; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.2; ctx.lineJoin = "round";
    ctx.beginPath(); ctx.arc(12, 7, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(7, 13); ctx.lineTo(17, 13); ctx.lineTo(16, 23); ctx.lineTo(14.5, 23);
    ctx.lineTo(13.7, 33); ctx.lineTo(11.1, 33); ctx.lineTo(10.5, 25); ctx.lineTo(9.9, 33);
    ctx.lineTo(7.3, 33); ctx.lineTo(6.5, 23); ctx.lineTo(5, 23); ctx.closePath();
    ctx.fill(); ctx.stroke();
    ctx.strokeStyle = "#1e66d0"; ctx.lineWidth = 3; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(16.5, 14.5); ctx.lineTo(22, 6.5); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(7.5, 14.5); ctx.lineTo(4.5, 21); ctx.stroke();
    ctx.fillStyle = "#f2c9a0"; ctx.strokeStyle = "#1e66d0"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(22.6, 5.4, 2, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    return c;
  })();

  // Destination (checkered flag) sprite: 28x36, anchor (6, 34)
  const destinationSprite = (() => {
    const { c, ctx } = makeCanvas(28, 36);
    ctx.fillStyle = "rgba(0,0,0,0.25)";
    ctx.beginPath(); ctx.ellipse(6, 34, 5, 1.4, 0, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#333";
    roundRect(ctx, 4.5, 2, 2.6, 32, 1); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.strokeStyle = "#222"; ctx.lineWidth = 1;
    ctx.fillRect(7, 3, 18, 13.5); ctx.strokeRect(7, 3, 18, 13.5);
    ctx.fillStyle = "#222";
    for (let row = 0; row < 3; row++) {
      for (let col = 0; col < 4; col++) {
        if ((row + col) % 2 === 0) ctx.fillRect(7 + col * 4.5, 3 + row * 4.5, 4.5, 4.5);
      }
    }
    return c;
  })();

  // Unserved rider: red diamond with a cross, 28x36, anchor (14, 34)
  const unservedSprite = (() => {
    const { c, ctx } = makeCanvas(28, 36);
    ctx.fillStyle = "rgba(0,0,0,0.25)";
    ctx.beginPath(); ctx.ellipse(14, 34, 5, 1.4, 0, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#b00020"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(14, 18); ctx.lineTo(14, 33); ctx.stroke();
    ctx.fillStyle = "#b00020"; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.lineJoin = "round";
    ctx.beginPath(); ctx.moveTo(14, 2); ctx.lineTo(26, 14); ctx.lineTo(14, 26); ctx.lineTo(2, 14); ctx.closePath();
    ctx.fill(); ctx.stroke();
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2.5; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(10, 10); ctx.lineTo(18, 18); ctx.moveTo(18, 10); ctx.lineTo(10, 18); ctx.stroke();
    return c;
  })();

  return { scale, carSprite, originSprite, destinationSprite, unservedSprite };
}

function createPlaybackLayer(map, onHit) {
  let sprites = createPlaybackSprites(window.devicePixelRatio || 1);
  let carsList = [];
  let requestsList = [];
  let currentNow = 0;
  let canvas = null;
  let ctx = null;
  let listeners = [];
  let lastDrawStats = { carsDrawn: 0, requestsDrawn: 0, drawMs: 0 };

  class PlaybackOverlay extends google.maps.OverlayView {
    onAdd() {
      canvas = document.createElement("canvas");
      canvas.className = "rhs-playback-canvas";
      canvas.style.position = "absolute";
      canvas.style.pointerEvents = "none";
      this.getPanes().overlayLayer.appendChild(canvas);
      ctx = canvas.getContext("2d");
      const redraw = () => this.draw();
      listeners = [
        map.addListener("bounds_changed", redraw),
        map.addListener("center_changed", redraw),
        map.addListener("zoom_changed", redraw),
        map.addListener("click", e => this.handleClick(e)),
      ];
    }
    onRemove() {
      listeners.forEach(l => google.maps.event.removeListener(l));
      listeners = [];
      if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
      canvas = null;
      ctx = null;
    }
    getProjector(projection) {
      const bounds = map.getBounds();
      if (bounds) {
        const sw = bounds.getSouthWest(), ne = bounds.getNorthEast();
        const pSW = projection.fromLatLngToContainerPixel(sw);
        const pNE = projection.fromLatLngToContainerPixel(ne);
        if (pSW && pNE) {
          const fast = createMercatorProjector({ lat: sw.lat(), lng: sw.lng() }, { lat: ne.lat(), lng: ne.lng() }, pSW, pNE);
          if (fast) return fast;
        }
      }
      return {
        x: (lng, lat) => projection.fromLatLngToContainerPixel(new google.maps.LatLng(lat, lng)).x,
        y: (lat, lng) => projection.fromLatLngToContainerPixel(new google.maps.LatLng(lat, lng)).y,
      };
    }
    draw() {
      if (!canvas || !ctx) return;
      const projection = this.getProjection();
      if (!projection) return;
      const div = map.getDiv();
      const w = div.clientWidth, h = div.clientHeight;
      if (w <= 0 || h <= 0) return;

      const t0 = performance.now();
      const originLatLng = projection.fromContainerPixelToLatLng(new google.maps.Point(0, 0));
      const topLeft = originLatLng ? projection.fromLatLngToDivPixel(originLatLng) : null;
      if (!topLeft) return;
      canvas.style.left = `${topLeft.x}px`;
      canvas.style.top = `${topLeft.y}px`;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cw = Math.round(w * dpr), ch = Math.round(h * dpr);
      if (canvas.width !== cw || canvas.height !== ch) {
        canvas.width = cw;
        canvas.height = ch;
        canvas.style.width = `${w}px`;
        canvas.style.height = `${h}px`;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const proj = this.getProjector(projection);
      const pad = 40;
      let requestsDrawn = 0, carsDrawn = 0;

      if (sprites.scale !== dpr) sprites = createPlaybackSprites(dpr);
      // Draw drop-off flags first, then waiting riders, then cars on top so cars stay clearly visible.
      // Integer pixel blits at matching DPR avoid per-car matrix transforms and resampling.
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      for (let pass = 0; pass < 3; pass++) {
        const wantKind = pass === 0 ? "destination" : pass === 1 ? "origin" : "unserved";
        const sprite = pass === 0 ? sprites.destinationSprite : pass === 1 ? sprites.originSprite : sprites.unservedSprite;
        const ax = Math.round((wantKind === "destination" ? 6 : 14) * dpr), ay = Math.round(34 * dpr);
        for (let i = 0; i < requestsList.length; i++) {
          const r = requestsList[i];
          if (r.kind !== wantKind) continue;
          const px = proj.x(r.lng, r.lat), py = proj.y(r.lat, r.lng);
          if (px < -pad || px > w + pad || py < -pad || py > h + pad) continue;
          ctx.drawImage(sprite, Math.round(px * dpr) - ax, Math.round(py * dpr) - ay);
          requestsDrawn++;
        }
      }

      const halfCar = Math.round(17 * dpr);
      for (let i = 0; i < carsList.length; i++) {
        const car = carsList[i];
        const px = proj.x(car.lng, car.lat), py = proj.y(car.lat, car.lng);
        if (px < -pad || px > w + pad || py < -pad || py > h + pad) continue;
        ctx.drawImage(sprites.carSprite(car.color, car.rotation), Math.round(px * dpr) - halfCar, Math.round(py * dpr) - halfCar);
        carsDrawn++;
      }
      lastDrawStats = { carsDrawn, requestsDrawn, drawMs: performance.now() - t0 };
    }
    handleClick(e) {
      if (!e || !e.latLng || !onHit) return;
      const projection = this.getProjection();
      if (!projection) return;
      const clickPx = projection.fromLatLngToContainerPixel(e.latLng);
      if (!clickPx) return;
      const proj = this.getProjector(projection);
      const hitRadiusSq = 18 * 18;
      // Check cars first (drawn on top), in reverse draw order.
      let best = null, bestDist = hitRadiusSq;
      for (let i = carsList.length - 1; i >= 0; i--) {
        const c = carsList[i];
        const dx = proj.x(c.lng, c.lat) - clickPx.x, dy = proj.y(c.lat, c.lng) - clickPx.y;
        const d2 = dx * dx + dy * dy;
        if (d2 <= bestDist) { bestDist = d2; best = { type: "car", item: c, now: currentNow }; }
      }
      if (!best) {
        for (let i = requestsList.length - 1; i >= 0; i--) {
          const r = requestsList[i];
          const dx = proj.x(r.lng, r.lat) - clickPx.x;
          const dy = (proj.y(r.lat, r.lng) - 16) - clickPx.y;
          const d2 = dx * dx + dy * dy;
          if (d2 <= bestDist) { bestDist = d2; best = { type: "request", item: r, now: currentNow }; }
        }
      }
      if (best) onHit(best);
    }
  }

  const overlay = new PlaybackOverlay();
  overlay.setMap(map);
  return {
    setFrame(cars, requests, now) {
      carsList = cars;
      requestsList = requests;
      currentNow = now;
      overlay.draw();
    },
    stats: () => ({ ...lastDrawStats, totalCars: carsList.length, totalRequests: requestsList.length }),
    destroy() { overlay.setMap(null); },
  };
}

window.__rhsPlayback = {
  pathMetrics,
  alongPath,
  alongPathByTime,
  pathHeading,
  findCarSegment,
  createWindowBuffer,
  computePlaybackFrame,
  createMercatorProjector,
};

async function playbackView(query) {
  const runKey = query.get("run") === "b" && config.compare_enabled ? "b" : "a";
  const first = await api(`/api/playback?run=${runKey}`);
  const start = first.simulation_start_at, end = first.simulation_end_at;
  let now = Math.min(Math.max(Number(query.get("at")) || start, start), end);
  let speed = [1, 10, 60, 300].includes(Number(query.get("speed"))) ? Number(query.get("speed")) : 60;
  let playing = false;
  // Matching decisions, in time order (see docs/tooling_spec.md section 5). selected indexes this list.
  const decisions = (await api(`/api/decisions?run=${runKey}`)).decisions;
  let selected = null;
  const wantedDecision = Number(query.get("decision")) - 1;
  if (wantedDecision >= 0 && wantedDecision < decisions.length) { selected = wantedDecision; now = decisions[selected].at; }
  app.innerHTML = `<h1>Playback</h1>
    <div class="playback-controls">
      <button id="pb-play">Play</button>
      ${[1, 10, 60, 300].map(s => `<button class="pb-speed" data-speed="${s}">${s}x</button>`).join("")}
      <input id="pb-slider" type="range" min="${start}" max="${end}" step="1" value="${now}">
      <form id="pb-jump"><input id="pb-jump-input" placeholder="T+600, 17:30 or 2026-01-07 17:30" title="A T+ offset, an epoch, or a local time (HH:MM[:SS], optionally with YYYY-MM-DD) in ${escapeHTML(displayTimezone())}" size="26"><button>Go</button></form>
      ${config.compare_enabled ? `<label>Run <select id="pb-run"><option value="a">${escapeHTML(runHeading("a"))}</option><option value="b">${escapeHTML(runHeading("b"))}</option></select></label>` : ""}
    </div>
    <div class="playback-decisions">
      <button id="pb-prev" title="Jump to the previous matching decision">&#9664; Previous decision</button>
      <button id="pb-next" title="Jump to the next matching decision">Next decision &#9654;</button>
      <span id="pb-decision" class="muted"></span>
    </div>
    <div class="playback-times">
      <span id="pb-time"></span>
      <span id="pb-range" class="muted">${escapeHTML(localCompact(start))} – ${escapeHTML(localFull(end))}</span>
    </div>
    <div id="pb-counters" class="playback-counters"></div>
    <div class="playback-legend">${playbackLegend()}</div>
    <div id="playback-map" class="map tall"></div>`;
  if (config.compare_enabled) { const sel = document.getElementById("pb-run"); sel.value = runKey; sel.onchange = () => navigate(`/playback?run=${sel.value}&at=${Math.round(now)}&speed=${speed}`); } // decisions are per run, so none stays selected
  const map = await makeMap(document.getElementById("playback-map"));

  // Double-buffered 900-second windows: preloaded ahead of the playhead so chunk
  // boundaries never clear markers or stall the animation loop.
  const windowSeconds = 900;
  const windowBuffer = createWindowBuffer({
    start,
    end,
    windowSeconds,
    loadWindow: async (from, to) => {
      const data = await api(`/api/playback?run=${runKey}&from=${from}&to=${to}`);
      if (data && data.requests) for (const r of data.requests) seenRequests.set(r.request_id, r);
      return data;
    },
  });
  // Every request seen in a playback window, kept after its window is dropped:
  // the selected decision's request may have ended windows ago.
  const seenRequests = new Map();
  const tracks = new Map(), lastKnownCars = new Map();
  let lastRequests = [];
  let fitted = false;
  let renderSeq = 0;

  const layer = map ? createPlaybackLayer(map, hit => {
    if (!infoWindow) infoWindow = new google.maps.InfoWindow();
    if (hit.type === "car") {
      const c = hit.item;
      infoWindow.setContent(`<div class="info"><strong>${supplyLink(c.supply_id)}</strong><br>${escapeHTML(label(c.state))}, riders aboard ${c.riders_aboard}<br>
        <a href="/supply/${encodeURIComponent(c.supply_id)}?at=${Math.round(hit.now)}">Supply view at ${offset(Math.round(hit.now))}</a></div>`);
      infoWindow.setPosition({ lat: c.lat, lng: c.lng });
      infoWindow.open({ map });
    } else {
      const r = hit.item.request;
      infoWindow.setContent(`<div class="info"><strong>${tripLink(r.request_id)}</strong> (${escapeHTML(r.status)})<br>Requested ${offset(r.requested_at)}
        ${r.pickup_at !== undefined ? `<br>Pickup ${offset(r.pickup_at)}` : ""}${r.dropoff_at !== undefined ? `<br>Dropoff ${offset(r.dropoff_at)}` : ""}
        ${r.canceled_at !== undefined ? `<br>Canceled ${offset(r.canceled_at)}` : ""}${r.supply_id ? `<br>Car ${supplyLink(r.supply_id)}` : ""}</div>`);
      infoWindow.setPosition({ lat: hit.item.lat, lng: hit.item.lng });
      infoWindow.open({ map });
    }
  }) : null;
  playbackCleanup = () => { clearHighlight(); layer?.destroy(); };
  window.__rhsPlaybackStats = () => layer ? layer.stats() : null;

  // Highlight of the selected decision: rings with labels on the car, the pickup and
  // the dropoff it was assigned, the car's current dropoffs, and a dashed line along the plan.
  let highlight = null;
  function ring(point, text, color) {
    if (config.google_maps_map_id && google.maps.marker) {
      const content = document.createElement("div");
      content.className = "rhs-ring";
      content.style.borderColor = color;
      content.innerHTML = `<span style="background:${color}">${escapeHTML(text)}</span>`;
      content.style.transform = "translateY(50%)";
      const marker = new google.maps.marker.AdvancedMarkerElement({ map, position: point, content, zIndex: 1000 });
      marker.__kind = "advanced";
      return marker;
    }
    return new google.maps.Marker({ map, position: point, zIndex: 1000, clickable: false,
      icon: { path: google.maps.SymbolPath.CIRCLE, scale: 22, strokeColor: color, strokeWeight: 4, strokeOpacity: 1, fillOpacity: 0, labelOrigin: new google.maps.Point(0, -2.6) },
      label: { text, color: "#000", fontWeight: "bold", fontSize: "12px", className: "rhs-ring-label" } });
  }
  function setRingPosition(marker, point) { if (marker.__kind === "advanced") marker.position = point; else marker.setPosition(point); }
  function clearHighlight() {
    if (!highlight) return;
    highlight.markers.forEach(removeIcon);
    highlight.line.setMap(null);
    highlight = null;
  }
  function showHighlight(d) {
    clearHighlight();
    const car = lastKnownCars.get(d.supply_id) || d.car;
    const stops = d.current_dropoffs.map(stop => ({ lat: stop.lat, lng: stop.lng }));
    const markers = [ring(car, `Car ${d.supply_id}`, highlightColors.car), ring(d.pickup, `Pickup ${d.request_id}`, highlightColors.stop),
      ring(d.dropoff, `Dropoff ${d.request_id}`, highlightColors.stop)];
    markers.carRing = markers[0];
    d.current_dropoffs.forEach(stop => markers.push(addIcon(map, stop, "current_dropoff", { title: `Current dropoff of ${stop.request_id}`, extend: false })));
    markers.push(addIcon(map, d.dropoff, "destination", { title: `Dropoff of ${d.request_id}`, extend: false }));
    const path = [car, ...stops, d.pickup, d.dropoff].map(p => ({ lat: p.lat, lng: p.lng }));
    const line = new google.maps.Polyline({ path, map, strokeColor: highlightColors.car, strokeOpacity: 0, zIndex: 999,
      icons: [{ icon: { path: "M 0,-1 0,1", strokeOpacity: 1, scale: 2.5, strokeColor: highlightColors.car }, offset: "0", repeat: "10px" }] });
    highlight = { markers, line, decision: d };
    // Frame the whole assignment (not closer than zoom 15).
    const bounds = new google.maps.LatLngBounds();
    path.forEach(p => bounds.extend(p));
    map.fitBounds(bounds, 90);
    google.maps.event.addListenerOnce(map, "idle", () => { if (map.getZoom() > 15) map.setZoom(15); });
  }

  let lastUiSecond = null, lastDecisionKey = undefined;
  const pbTimeEl = document.getElementById("pb-time");
  const pbSliderEl = document.getElementById("pb-slider");
  const pbCountersEl = document.getElementById("pb-counters");
  const pbPrevEl = document.getElementById("pb-prev");
  const pbNextEl = document.getElementById("pb-next");
  const pbDecisionEl = document.getElementById("pb-decision");
  function drawFrame(data, atNow) {
    const frame = computePlaybackFrame({ data, now: atNow, end, tracks, lastKnownCars, lastRequests });
    if (!frame.carried) lastRequests = frame.requestsList;
    if (layer) layer.setFrame(frame.carsList, frame.requestsList, atNow);
    if (map) {
      const d = selected === null ? null : decisions[selected];
      // The decision stays selected once its highlight ends, so Previous and Next still step from it.
      if (!d || atNow >= decisionHighlightEnd(d, seenRequests.get(d.request_id), decisions)) clearHighlight();
      else {
        if (!highlight || highlight.decision !== d) showHighlight(d);
        const point = lastKnownCars.get(d.supply_id);
        if (point) setRingPosition(highlight.markers.carRing, { lat: point.lat, lng: point.lng });
      }
    }
    const t = Math.round(atNow);
    updateDecisionControls();
    if (t !== lastUiSecond) {
      lastUiSecond = t;
      pbTimeEl.innerHTML = offset(t);
      pbSliderEl.value = t;
      pbSliderEl.title = timeText(t);
      const counter = (text, hint) => `<span title="${escapeHTML(hint)}">${text}</span>`;
      pbCountersEl.innerHTML =
        `Riders: ${counter(`waiting ${frame.open}`, playbackHints.waiting)} · ${counter(`riding ${frame.active}`, playbackHints.riding)}` +
        (config.unserved_requests ? ` · ${counter(`unserved ${frame.unserved}`, "Riders requested by now whom the schedule never serves")}` : "") +
        ` &nbsp;|&nbsp; Cars: ` + playbackStates.map(s => counter(`<span class="swatch" style="background:${stateColors[s]}"></span>${escapeHTML(label(s))} ${frame.byState[s]}`, playbackHints[s])).join(" · ");
    }
  }

  async function render() {
    const seq = ++renderSeq;
    const readyData = windowBuffer.getReady(now);
    windowBuffer.prefetchAround(now, speed);
    if (readyData) {
      drawFrame(readyData, now);
    } else {
      // Keep the last frame visible while the requested window loads.
      if (lastKnownCars.size > 0) drawFrame(null, now);
      const loaded = await windowBuffer.ensure(now);
      if (seq !== renderSeq || !document.getElementById("playback-map")) return;
      if (loaded) drawFrame(loaded, now);
    }
    if (map && !fitted) {
      fitted = true;
      if (selected === null) fitActivity(map, await api(`/api/playback?run=${runKey}&from=${start}&to=${end}`));
    }
  }
  // Previous and Next step by index while the playhead is at the selected decision's
  // time. Otherwise (nothing selected, or the playhead has moved) they go by time.
  const atSelected = () => selected !== null && Math.round(now) === decisions[selected].at;
  function previousDecision() {
    if (atSelected()) return selected - 1;
    let lo = 0, hi = decisions.length - 1, ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (decisions[mid].at < now) { ans = mid; lo = mid + 1; }
      else hi = mid - 1;
    }
    return ans;
  }
  function nextDecision() {
    if (atSelected()) return selected + 1 < decisions.length ? selected + 1 : -1;
    // With nothing selected, a decision exactly at the playhead is the next one (the run's first starts at its beginning).
    let lo = 0, hi = decisions.length - 1, ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (selected === null ? decisions[mid].at >= now : decisions[mid].at > now) { ans = mid; hi = mid - 1; }
      else lo = mid + 1;
    }
    return ans;
  }
  function updateDecisionControls() {
    pbPrevEl.disabled = previousDecision() < 0;
    pbNextEl.disabled = nextDecision() < 0;
    if (selected === lastDecisionKey) return;
    lastDecisionKey = selected;
    const d = selected === null ? null : decisions[selected];
    pbDecisionEl.innerHTML = !d
      ? `Decision &ndash; of ${decisions.length}: step through each car and request pairing the matcher chose`
      : `<strong>Decision ${d.index} of ${decisions.length}</strong> &middot; ${offset(d.at, "compact")} &middot; car ${supplyLink(d.supply_id)} &middot; request ${tripLink(d.request_id)}` +
        (d.reassigned_from ? ` &middot; reassigned from ${supplyLink(d.reassigned_from)}` : "") +
        (d.forward_dispatch ? ` &middot; driver assignment queueing: first drops off ${d.current_dropoffs.map(stop => tripLink(stop.request_id)).join(", ")}` : "");
  }
  function selectDecision(k) {
    if (k < 0 || k >= decisions.length) return;
    selected = k;
    now = decisions[k].at;
    render(); if (!playing) syncURL();
  }
  function syncURL() {
    history.replaceState(null, "", `${base}/playback?${runKey === "b" ? "run=b&" : ""}at=${Math.round(now)}&speed=${speed}${selected !== null ? `&decision=${selected + 1}` : ""}`);
  }
  function setPlaying(on) {
    playing = on;
    document.getElementById("pb-play").textContent = on ? "Pause" : "Play";
    if (playbackTimer) cancelAnimationFrame(playbackTimer);
    playbackTimer = null;
    if (!on) { syncURL(); return; }
    let last = performance.now();
    const tick = ts => {
      if (!document.getElementById("playback-map")) return; // navigated away
      const dt = Math.min((ts - last) / 1000, 0.25);
      last = ts;
      const nextNow = Math.min(end, now + dt * speed);
      windowBuffer.prefetchAround(nextNow, speed);
      const readyData = windowBuffer.getReady(nextNow);
      if (readyData) {
        now = nextNow;
        drawFrame(readyData, now);
      } else {
        // Double-buffer: keep the last known car states visible while the next window loads.
        windowBuffer.ensure(nextNow).catch(() => {});
        drawFrame(null, now);
      }
      if (now >= end) { setPlaying(false); return; }
      if (playing) playbackTimer = requestAnimationFrame(tick);
    };
    playbackTimer = requestAnimationFrame(tick);
  }
  function highlightSpeed() { document.querySelectorAll(".pb-speed").forEach(b => b.classList.toggle("active", Number(b.dataset.speed) === speed)); }
  document.getElementById("pb-play").onclick = () => { if (now >= end) now = start; setPlaying(!playing); };
  document.querySelectorAll(".pb-speed").forEach(b => b.onclick = () => { speed = Number(b.dataset.speed); highlightSpeed(); if (!playing) syncURL(); });
  document.getElementById("pb-prev").onclick = () => selectDecision(previousDecision());
  document.getElementById("pb-next").onclick = () => selectDecision(nextDecision());
  // Scrubbing or jumping to a time leaves the decision highlight.
  document.getElementById("pb-slider").oninput = e => { now = Number(e.target.value); selected = null; render(); if (!playing) syncURL(); };
  document.getElementById("pb-jump").onsubmit = e => {
    e.preventDefault();
    const text = document.getElementById("pb-jump-input").value.trim();
    const target = parseJump(text, start, now);
    document.getElementById("pb-jump-input").classList.toggle("invalid", target === null);
    if (target === null) return;
    now = Math.min(Math.max(target, start), end);
    selected = null;
    render(); if (!playing) syncURL();
  };
  highlightSpeed();
  await render();
}
async function decisionsView() {
  app.innerHTML = `<h1>Matching decisions</h1><p>TBD. This view is reserved for a later spec (docs/tooling_spec.md section 5).</p>`;
}

// ---------- Router ----------
async function route() {
  const url = new URL(location.href);
  const parts = url.pathname.slice(base.length).split("/").filter(Boolean).map(decodeURIComponent);
  if (playbackTimer) { cancelAnimationFrame(playbackTimer); playbackTimer = null; }
  if (playbackCleanup) { playbackCleanup(); playbackCleanup = null; }
  app.innerHTML = "Loading…";
  try {
    if (parts.length === 0) await dashboardView();
    else if (parts[0] === "trips" && parts.length === 1) await tripsView(url.searchParams);
    else if (parts[0] === "trips") await tripView(parts[1]);
    else if (parts[0] === "supply" && parts.length === 1) await supplyListView();
    else if (parts[0] === "supply") await supplyView(parts[1], url.searchParams);
    else if (parts[0] === "compare" && parts.length === 1) await compareView();
    else if (parts[0] === "compare" && parts[1] === "trips") await compareTripView(parts[2]);
    else if (parts[0] === "decisions") await decisionsView();
    else if (parts[0] === "playback") await playbackView(url.searchParams);
    else app.innerHTML = "<h1>Not found</h1>";
  } catch (error) {
    app.innerHTML = `<div class="banner bad">${escapeHTML(error.message)}</div>`;
  }
}
function navigate(path) { history.pushState(null, "", inBase(path) ? path : base + path); route(); }
document.addEventListener("click", e => {
  const a = e.target.closest("a");
  if (a && a.origin === location.origin && inBase(a.pathname) && !a.target && !e.metaKey && !e.ctrlKey) { e.preventDefault(); navigate(a.pathname + a.search); }
});
window.addEventListener("popstate", route);
(async () => {
  config = await api("/api/config");
  if (!config.compare_enabled) document.getElementById("compare-link").classList.add("disabled");
  document.getElementById("tz-label").textContent = `Times in ${displayTimezone()}${config.timezone ? "" : " (browser)"}`;
  document.getElementById("tz-label").title = `Time zone source: ${config.timezone_source}`;
  route();
})();
