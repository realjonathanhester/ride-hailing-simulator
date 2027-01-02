// Cloudflare Worker for https://jonathanhester.com/ride-hailing-simulator.
// Everything is a static asset written by site/export. The Worker only maps
// paths to files and can add a restricted Google Maps browser key.
const root = "/ride-hailing-simulator";
const levelPath = /^\/(\d+-requests?-per-minute(?:-perfect-foresight)?)(\/.*)?$/;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method !== "GET" && request.method !== "HEAD") return new Response("Method not allowed", { status: 405 });
    if (url.pathname === root) return Response.redirect(new URL(root + "/" + url.search, url), 301);
    if (!url.pathname.startsWith(root + "/")) return new Response("Not found", { status: 404 });
    const rest = url.pathname.slice(root.length);
    const asset = path => env.ASSETS.fetch(new Request(new URL(root + path, url), request));

    if (rest === "/") return asset("/index.html");
    if (rest === "/matching-comparison") return Response.redirect(new URL(root + "/matching-comparison/" + url.search, url), 301);
    if (rest === "/matching-comparison/") return asset("/matching-comparison/index.html");
    if (rest.startsWith("/static/")) return asset(rest);
    if (rest.startsWith("/data/")) {
      // Set GOOGLE_MAPS_BROWSER_KEY (a Worker secret) only to a key that is
      // restricted to this site's referrers. Without it, maps stay disabled.
      if (env.GOOGLE_MAPS_BROWSER_KEY && rest.endsWith("/config.json")) {
        const response = await env.ASSETS.fetch(new URL(url.pathname, url));
        if (!response.ok) return response;
        return Response.json({ ...await response.json(), maps_enabled: true, google_maps_api_key: env.GOOGLE_MAPS_BROWSER_KEY },
          { headers: { "Cache-Control": "no-store" } });
      }
      return asset(rest);
    }
    const level = rest.match(levelPath);
    if (!level) return new Response("Not found", { status: 404 });
    if (level[2] === undefined) return Response.redirect(new URL(root + rest + "/" + url.search, url), 301);
    return asset(`/${level[1]}/index.html`); // the viewer routes the rest in the browser
  },
};
