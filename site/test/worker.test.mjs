// Run from the repository root: node --test site/test/worker.test.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import worker from "../worker.js";

const levels = JSON.parse(await readFile(new URL("../manifest.json", import.meta.url), "utf8")).levels;
const env = {
  ASSETS: {
    async fetch(request) {
      const url = new URL(typeof request === "string" || request instanceof URL ? request : request.url);
      return new Response(url.pathname, { status: 200 });
    },
  },
};
const get = (path, options) =>
  worker.fetch(new Request("https://example.com" + path, options), env);

test("matching comparison route", async () => {
  const redirect = await get("/ride-hailing-simulator/matching-comparison?source=index");
  assert.equal(redirect.status, 301);
  assert.equal(redirect.headers.get("Location"), "https://example.com/ride-hailing-simulator/matching-comparison/?source=index");
  const page = await get("/ride-hailing-simulator/matching-comparison/");
  assert.equal(page.status, 200);
  assert.equal(await page.text(), "/ride-hailing-simulator/matching-comparison/index.html");
});

test("existing index and every published level keep their routes", async () => {
  const index = await get("/ride-hailing-simulator/");
  assert.equal(await index.text(), "/ride-hailing-simulator/index.html");
  const root = await get("/ride-hailing-simulator");
  assert.equal(root.status, 301);
  for (const level of levels.filter(l => l.published)) {
    const base = "/ride-hailing-simulator/" + level.slug;
    assert.equal((await get(base)).status, 301);
    for (const view of ["/", "/playback", "/trips", "/supply", "/trips/request_1"]) {
      const response = await get(base + view);
      assert.equal(response.status, 200);
      assert.equal(await response.text(), base + "/index.html");
    }
    const data = await get("/ride-hailing-simulator/data/" + level.slug + "/config.json");
    assert.equal(await data.text(), "/ride-hailing-simulator/data/" + level.slug + "/config.json");
  }
});

test("other routes remain outside this Worker", async () => {
  for (const path of ["/", "/tahoe-youth-sports", "/tahoe-youth-sports/", "/ride-hailing-simulator/matching-comparison/unknown"]) {
    assert.equal((await get(path)).status, 404);
  }
  assert.equal((await get("/ride-hailing-simulator/matching-comparison/", { method: "POST" })).status, 405);
});

test("perfect-foresight playback route beside 64 requests per minute", async () => {
  const base = "/ride-hailing-simulator/64-requests-per-minute-perfect-foresight";
  assert.equal((await get(base)).status, 301);
  for (const view of ["/", "/playback", "/trips", "/supply"]) {
    const response = await get(base + view);
    assert.equal(response.status, 200);
    assert.equal(await response.text(), base + "/index.html");
  }
  assert.equal((await get("/ride-hailing-simulator/64-requests-per-minute-other/playback")).status, 404);
});
