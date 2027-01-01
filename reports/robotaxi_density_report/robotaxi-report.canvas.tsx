import { Page, Section, Text, Table, Rows, Callout, NumberedList, BulletList, TableOfContents, Image, Legend, useGrokTheme } from "grok/canvas";

type Series = { name: string; means: number[]; reps: number[][] };
type Mark = { at: number; label: string; row: number };

// Assumed weekday 6-8 PM trips per minute in the simulated 134 sq mi footprint (see Assumptions).
const MARKS: Mark[] = [
  { at: 12, label: "Tesla assumption: ~12/min", row: 0 },
  { at: 57, label: "Uber assumption: ~57/min", row: 1 },
];

const LEVELS = [1, 2, 4, 8, 16, 32, 64, 128];

// Steady state (first request + 1,200 s to the last request), at K*, from the PR #74 run outputs.
const TPH: Series[] = [
  { name: "Trips per online car-hour", means: [2.036, 2.679, 3.035, 3.529, 3.913, 4.144, 4.396, 4.503], reps: [[2.334, 2.023, 1.752], [2.871, 2.497, 2.668], [3.035], [3.529], [3.913], [4.144], [4.396], [4.503]] },
];
const UTIL: Series[] = [
  { name: "Utilization (share of online time on a trip)", means: [30.2, 39.8, 47.1, 53.8, 58.4, 61.3, 65.6, 67.2], reps: [[35.1, 31.3, 24.2], [44.2, 35.6, 39.5], [47.1], [53.8], [58.4], [61.3], [65.6], [67.2]] },
  { name: "Empty-driving share of distance", means: [31.2, 29.7, 28.3, 25.5, 23.8, 22.3, 20.6, 19.2], reps: [[31.6, 33.0, 29.1], [29.6, 31.9, 27.4], [28.3], [25.5], [23.8], [22.3], [20.6], [19.2]] },
];
const WAITS: Series[] = [
  { name: "25th percentile", means: [209, 202, 242, 182, 171, 148, 137, 117], reps: [[204, 213, 210], [224, 185, 196], [242], [182], [171], [148], [137], [117]] },
  { name: "Median", means: [310, 297, 343, 296, 280, 260, 254, 239], reps: [[312, 310, 308], [325, 288, 277], [343], [296], [280], [260], [254], [239]] },
  { name: "p90", means: [572, 588, 579, 592, 585, 577, 592, 584], reps: [[548, 599, 569], [580, 587, 597], [579], [592], [585], [577], [592], [584]] },
];

// Interpolated crossings of an assumption marker with each plotted line, linear in log2 of demand
// between ladder levels (the interpolation used throughout this report).
type CrossingLabel = { dx: number; dy: number; anchor: "start" | "end" | "middle" };
const CROSS_LABELS: Record<string, CrossingLabel> = {
  "Trips per online car-hour": { dx: 11, dy: -8, anchor: "start" },
  "Utilization (share of online time on a trip)": { dx: 11, dy: -8, anchor: "start" },
  "Empty-driving share of distance": { dx: 11, dy: 16, anchor: "start" },
  "25th percentile": { dx: 11, dy: 16, anchor: "start" },
  "Median": { dx: 11, dy: -8, anchor: "start" },
  "p90": { dx: 0, dy: 20, anchor: "middle" },
};
function labelFor(name: string, v: number): string {
  if (name.startsWith("Trips")) return v.toFixed(2);
  if (name.includes("share")) return v.toFixed(1) + "%";
  return Math.round(v) + " s";
}

function LadderChart(props: { series: Series[]; yMin: number; yMax: number; ticks: number[]; yLabel: string; fmt: (v: number) => string; hLine?: { value: number; label: string }; marks?: Mark[]; crossings?: number[] }) {
  const theme = useGrokTheme();
  const W = 680;
  const H = 300;
  const L = 56;
  const R = 16;
  const T = 16;
  const B = 56;
  const pw = W - L - R;
  const ph = H - T - B;
  const xs = (i: number) => L + 14 + (i * (pw - 28)) / 7;
  const ys = (v: number) => T + ph - ((v - props.yMin) / (props.yMax - props.yMin)) * ph;
  return (
    <svg viewBox={"0 0 " + W + " " + H} width="100%" role="img" aria-label={props.yLabel + " by trip requests per minute"}>
      {props.ticks.map((t: number) => (
        <g key={"y" + t}>
          <line x1={L} x2={W - R} y1={ys(t)} y2={ys(t)} stroke={theme.border.subtle} strokeWidth={1} />
          <text x={L - 8} y={ys(t) + 4} textAnchor="end" fontSize={11} fill={theme.text.tertiary}>{props.fmt(t)}</text>
        </g>
      ))}

      {props.hLine ? (
        <g>
          <line x1={L} x2={W - R} y1={ys(props.hLine.value)} y2={ys(props.hLine.value)} stroke={theme.dataviz.other} strokeWidth={1.5} strokeDasharray="6 4" />
          <text x={L + 6} y={ys(props.hLine.value) - 5} fontSize={11} fill={theme.text.secondary}>{props.hLine.label}</text>
        </g>
      ) : null}
      {LEVELS.map((lv: number, i: number) => (
        <text key={"x" + lv} x={xs(i)} y={H - B + 18} textAnchor="middle" fontSize={11} fill={theme.text.tertiary}>{lv}</text>
      ))}
      <text x={L + pw / 2} y={H - 10} textAnchor="middle" fontSize={11} fill={theme.text.secondary}>Trip requests per minute (log scale)</text>
      <text x={14} y={T + ph / 2} textAnchor="middle" fontSize={11} fill={theme.text.secondary} transform={"rotate(-90 14 " + (T + ph / 2) + ")"}>{props.yLabel}</text>
      {props.series.map((s: Series, k: number) => {
        const color = theme.dataviz.categorical[k % 3];
        const path = s.means.map((m: number, i: number) => (i === 0 ? "M" : "L") + xs(i) + " " + ys(m)).join(" ");
        return (
          <g key={s.name}>
            <path d={path} fill="none" stroke={color} strokeWidth={2} />
            {s.reps.map((rs: number[], i: number) =>
              rs.length > 1
                ? rs.map((v: number, j: number) => (
                    <circle key={i + "-" + j} cx={xs(i) + (j - (rs.length - 1) / 2) * 8} cy={ys(v)} r={3} fill={color} fillOpacity={0.45} />
                  ))
                : null
            )}
            {s.means.map((m: number, i: number) => (
              <circle key={"m" + i} cx={xs(i)} cy={ys(m)} r={4.5} fill={color} stroke={theme.bg.base} strokeWidth={1.5} />
            ))}
          </g>
        );
      })}
      {props.marks && props.crossings
        ? props.marks
            .filter((m: Mark) => props.crossings!.includes(m.at))
            .map((m: Mark) =>
              props.series.map((s: Series, k: number) => {
                const color = theme.dataviz.categorical[k % 3];
                const lx = Math.log2(m.at);
                const lo = Math.floor(lx);
                const t = lx - lo;
                const v = t === 0 ? s.means[lo] : s.means[lo] + t * (s.means[lo + 1] - s.means[lo]);
                const off = CROSS_LABELS[s.name] ?? { dx: 10, dy: -8, anchor: "start" as const };
                return (
                  <g key={"cross" + m.at + s.name}>
                    <circle cx={xs(lx)} cy={ys(v)} r={7.5} fill={theme.bg.base} stroke={color} strokeWidth={2.5} />
                    <circle cx={xs(lx)} cy={ys(v)} r={3.5} fill={color} />
                    <text x={xs(lx) + off.dx} y={ys(v) + off.dy} textAnchor={off.anchor} fontSize={11.5} fontWeight={600} fill={theme.text.primary} stroke={theme.bg.base} strokeWidth={3.5} paintOrder="stroke">{labelFor(s.name, v)}</text>
                  </g>
                );
              })
            )
        : null}
      {props.marks
        ? props.marks.map((m: Mark) => {
            const x = xs(Math.log2(m.at));
            const yText = T + 12 + m.row * 15;
            const left = m.at > 32;
            return (
              <g key={"mark" + m.label}>
                <line x1={x} x2={x} y1={T} y2={T + ph} stroke={theme.text.primary} strokeWidth={1.6} strokeDasharray="6 4" />
                <text x={left ? x - 6 : x + 6} y={yText} textAnchor={left ? "end" : "start"} fontSize={11} fontWeight={600} fill={theme.text.primary} stroke={theme.bg.base} strokeWidth={3} paintOrder="stroke">{m.label}</text>
              </g>
            );
          })
        : null}
    </svg>
  );
}


type BarPanelSpec = {
  title: string;
  sub: string;
  values: [number, number, number];
  yMin: number;
  yMax: number;
  ticks: number[];
  fmt: (v: number) => string;
  hLine?: { value: number; label: string };
};

const MATCHING_CONFIG_LABELS = ["Baseline + queueing", "All improvements", "Perfect foresight*"];

function MatchingComparisonChart(props: { ariaLabel: string; panels: BarPanelSpec[] }) {
  const theme = useGrokTheme();
  const W = 680;
  const H = 235;
  const gap = 22;
  const padL = 8;
  const padR = 8;
  const panelW = (W - padL - padR - gap * (props.panels.length - 1)) / props.panels.length;
  const plotL = 42;
  const plotR = 8;
  const plotT = 36;
  const plotB = 46;
  const pw = panelW - plotL - plotR;
  const ph = H - plotT - plotB;
  const barColors = [theme.text.tertiary, theme.dataviz.primary, theme.dataviz.secondary];

  return (
    <svg viewBox={"0 0 " + W + " " + H} width="100%" role="img" aria-label={props.ariaLabel}>
      {props.panels.map((p: BarPanelSpec, pi: number) => {
        const ox = padL + pi * (panelW + gap);
        const ys = (v: number) => plotT + ph - ((v - p.yMin) / (p.yMax - p.yMin)) * ph;
        const slotW = pw / 3;
        const barW = slotW * 0.58;
        return (
          <g key={p.title} transform={"translate(" + ox + ",0)"}>
            <text x={plotL + pw / 2} y={14} textAnchor="middle" fontSize={11} fontWeight={600} fill={theme.text.primary}>{p.title}</text>
            <text x={plotL + pw / 2} y={27} textAnchor="middle" fontSize={9.5} fill={theme.text.secondary}>{p.sub}</text>
            {p.ticks.map((t: number) => (
              <g key={"y" + t}>
                <line x1={plotL} x2={plotL + pw} y1={ys(t)} y2={ys(t)} stroke={theme.border.subtle} strokeWidth={1} />
                <text x={plotL - 5} y={ys(t) + 3.5} textAnchor="end" fontSize={9.5} fill={theme.text.tertiary}>{t}</text>
              </g>
            ))}
            {p.values.map((v: number, i: number) => {
              const bx = plotL + i * slotW + (slotW - barW) / 2;
              const by = ys(v);
              const bh = Math.max(0, plotT + ph - by);
              return (
                <g key={MATCHING_CONFIG_LABELS[i]}>
                  <rect x={bx} y={by} width={barW} height={bh} rx={2} fill={barColors[i]} />
                  <text x={bx + barW / 2} y={by - 4} textAnchor="middle" fontSize={9.5} fontWeight={600} fill={theme.text.primary}>{p.fmt(v)}</text>
                  <text x={bx + barW / 2} y={plotT + ph + 14} textAnchor="middle" fontSize={8.5} fill={theme.text.secondary}>
                    {i === 0 ? "Baseline +" : i === 1 ? "Matcher + all" : "Perfect"}
                  </text>
                  <text x={bx + barW / 2} y={plotT + ph + 25} textAnchor="middle" fontSize={8.5} fill={theme.text.secondary}>
                    {i === 0 ? "queueing" : i === 1 ? "improvements" : "foresight*"}
                  </text>
                </g>
              );
            })}
            {p.hLine ? (
              <g>
                <line x1={plotL} x2={plotL + pw} y1={ys(p.hLine.value)} y2={ys(p.hLine.value)} stroke={theme.dataviz.other} strokeWidth={1.3} strokeDasharray="5 3" />
                <text x={plotL + pw - 2} y={ys(p.hLine.value) - 4} textAnchor="end" fontSize={8.5} fontWeight={600} fill={theme.dataviz.other}>{p.hLine.label}</text>
              </g>
            ) : null}
          </g>
        );
      })}
    </svg>
  );
}

export default function App() {
  const pct = (v: number) => v + "%";
  return (
    <Page
      title="Robotaxi density economics in Austin: standalone app vs Uber's pooled demand"
      summary="How current Tesla, running its own app, and current Uber compare on utilization, trips per car-hour, empty miles and rider waits in Austin, measured by replaying real Austin trips on real roads; how that gap changes as both services gain density; and what a standalone app gives up against a pooled network."
      width="column"
      sources={[
        "Simulator data: github.com/realjonathanhester/ride-hailing-simulator, reports/insights_data/density_ladder_osrm_rates (PR #74, commit 5c5a080, Dec 16, 2026)",
        "Tesla Austin launch, monitor removal, area history: robotaxireport.com/cities/austin (Dec 14, 2026); robotaxistats.com/services/tesla/austin-tx (Dec 2, 2026)",
        "Tesla Austin area ~690 sq mi: driveteslacanada.ca/news/tesla-robotaxi-austin-service-area-expansion (Dec 2, 2026); robotaxistatus.com (Dec 16, 2026)",
        "Tesla Austin fleet: robotaxireport.com/data/how-many-robotaxis-are-on-the-road (Dec 14, 2026, community count 833); hoodline.com (Dec 3, 2026, Kimbal Musk's ~700, unverified)",
        "Tesla booking in its own app only: avwhere.com/operators/tesla (Dec 16, 2026)",
        "Waymo Austin: axios.com/local/austin/2026/04/28/waymo-austin-future-freeway (Apr 28, 2026); avwhere.com/cities/us-tx-austin (Dec 16, 2026); robotaxiatlas.com/austin (Nov 23, 2026)",
        "Waymo's own app from Jan 2028: theverge.com/transportation/1037667 (Nov 20, 2026)",
        "Uber's ~30% claim: posthypetech.com/posts/uber-robotaxi-utilization-claim (Nov 6, 2026), quoting Uber Q3 2026 prepared remarks of Nov 4, 2026; startuphub.ai (Dec 8, 2026)",
        "Basemap: OpenStreetMap contributors (ODbL). Trips: RideAustin open data, 2016-17.",
        "Uber estimate, Chicago ride-hail trips: City of Chicago Data Portal, Transportation Network Providers trips (data.cityofchicago.org, dataset 8bbv-3wbe), weekdays Sep 1 to Oct 31, 2026, queried Dec 20, 2026",
        "Uber estimate, populations July 1, 2025: Census Bureau city estimates (sub-est2025) and metro estimates (cbsa-est2025)",
        "Uber estimate, Uber 76% of US ride-hail trips: aggregationtheory.world/market/internet-ridehail (2025 benchmark, Gridwise driver-panel data)",
        "Tesla estimate, Waymo ~4,000 vehicles and 500,000 paid rides a week: robotaxireport.com/data/how-many-robotaxis-are-on-the-road (Dec 14, 2026, citing TechCrunch Sep 24, 2026)",
        "Tesla estimate cross-check, 438,000 Austin driverless miles in the week to Oct 18, 2026: electrek.co/2026/10/27/musk-robotaxi-victory-waymo-austin-miles (Oct 27, 2026)",
        "Matching features: repository reports/insights_data/osrm_reruns_of_four_report_studies (real-road reruns of fleet size, batching windows, driver reassignment modes and driver assignment queueing, Dec 20, 2026) and reports/insights_data/density_ladder_osrm_rates_replicates_and_fixed_supply (extra replicates and fixed supply per request); repositioning ablations from earlier real-road simulator runs on the box (Dec 2026)",
        "Perfect-foresight schedule (64 requests/min, 1,532 shifts): offline optimal solver Solve B replay-verified results at /workspace/optimal_solver_64_rerun_stabilized/results/ (solve_summary.json, solution_b_metrics.json), paired with the baseline dispatch + driver assignment queueing run at /workspace/rate_ladder_plan/ladder_run/cells/rate_64_replicate_0/multiple_7.68_replicate_0/k_1532/output/",
        "Matcher with all improvements (64 requests/min, 1,532 shifts): serial OSRM run on the same requests.csv and supply_ramped.csv at /workspace/robotaxi_report_matching_rework_work/runs/all_improvements_output/ (driver assignment queueing, tuned supply repositioning, and 20 s batch assignment; reassignment_enabled = false)",
      ]}
    >
      <TableOfContents
        items={[
          { label: "Summary", id: "summary" },
          { label: "Assumptions", id: "assumptions" },
          { label: "Tesla: standalone or on Uber?", id: "tesla" },
          { label: "The Austin robotaxi contest", id: "context" },
          { label: "Fleet efficiency and density", id: "efficiency" },
          { label: "Waits and density", id: "waits" },
          { label: "Where the trips are", id: "map" },
          { label: "The question and how we answer it", id: "question" },
          { label: "Setup", id: "setup" },
          { label: "Findings from the real-road reruns", id: "directional" },
          { label: "Data gaps and next runs", id: "gaps" },
          { label: "Caveats and method notes", id: "caveats" },
          { label: "Supply/demand matching technology (Question 3)", id: "matching" },
        ]}
      />

      <Section id="summary" heading="Summary">
        <NumberedList
          items={[
            "Utilization is the headline. At the assumed weekday 6 to 8 PM levels in the simulated 134 sq mi footprint, Tesla runs its own app at about 12 trips/min and Uber at about 57, about 4.75 times as many. Read off the ladder the same way the charts do, Tesla's cars spend 56.5% of their online time carrying a rider and Uber's 64.9%: Uber's utilization is 8.4 points higher, or about 15% higher relative to Tesla's. Tesla completes 3.75 trips per online car-hour and Uber 4.35, so Uber's cars complete about 16% more trips per hour (0.60 more). Tesla drives 24.5% of its distance empty against 20.9% for Uber.",
            "Riders wait less with Uber. The 25th-percentile wait is 176 s for Tesla and 139 s for Uber, and the median is 287 s against 255 s. The p90 wait is about the same (588 s and 589 s), because each level's fleet is sized so the p90 just meets the 600 s bar.",
            "The gap shrinks as both services gain density, but it does not close. If both doubled their trips per minute, keeping the same roughly 4.75-to-1 ratio, Tesla would be at about 24 and Uber at about 114. Utilization would be about 60.1% against 66.9%, a gap of 6.8 points (about 11% relative) instead of 8.4 points (about 15%). Trips per online car-hour would be about 4.05 against 4.49, a gap of 11% instead of 16%. The empty-driving gap would stay about 3.5 points, and the median wait gap would shrink only from about 32 s to about 27 s. Density pays steeply at first and then flattens: each online car-hour completes 2.04 trips at 1 request/min, 4.14 at 32 (about double) and 4.50 at 128, only 8.7% more than at 32. If Tesla alone grew toward Uber's current level, about half of today's gap in trips per car-hour would close by about 24 trips/min (4.05), and about 90% by about 48 (4.29).",
            "What a standalone app gives up against a pooled network depends on its share. In a pooled market of 128 requests/min, the densest level run, a standalone app with half the demand completes 2.4% fewer trips per online car-hour than the pool; with a quarter, 8.0% fewer; with an eighth, 13.1%; with a sixteenth, 21.6%. It also needs more cars online for the same demand: 2.2%, 8.1%, 15.7% and 30.8% more at those shares. Uber says AV partners on its network run about 30% more trips per vehicle per day than standalone fleets (unverified; Uber published no data). On our ladder, today's assumed Tesla and Uber levels are about 16% apart in trips per online car-hour, and a 28% gap separates 8 and 128 requests/min. Uber's figure is trips per vehicle per day, which also depends on hours online.",
            "Tesla's reported 700 to 833 Austin vehicles (outside counts, unverified) fall between our 32 and 64 requests/min levels, which keep about 446 and 844 cars online, nearer 64. But Tesla spreads its cars over about 690 sq mi, five times our trips' 134 sq mi footprint, so its demand density is lower than that level suggests.",
          ]}
        />
        <Section heading="Trips per online car-hour">
          <LadderChart series={TPH} yMin={1.5} yMax={5} ticks={[1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]} yLabel="Trips per online car-hour" fmt={(v: number) => v.toFixed(1)} marks={MARKS} crossings={[12, 57]} />
          <Text>Steady state, at the smallest fleet that meets the service bar. Ringed dots mark where the Tesla assumption (about 12 trips/min) and the Uber assumption (about 57 trips/min) cross the line, interpolated between neighboring levels.</Text>
        </Section>
        <Section heading="Utilization and empty driving">
          <LadderChart series={UTIL} yMin={0} yMax={80} ticks={[0, 20, 40, 60, 80]} yLabel="Percent" fmt={pct} marks={MARKS} crossings={[12, 57]} />
          <Legend names={["Utilization (share of online time on a trip)", "Empty-driving share of distance"]} />
          <Text>Steady state. Ringed dots mark where the Tesla (about 12 trips/min) and Uber (about 57 trips/min) assumptions cross each line.</Text>
        </Section>
        <Section heading="Wait percentiles">
          <LadderChart series={WAITS} yMin={0} yMax={700} ticks={[0, 100, 200, 300, 400, 500, 600, 700]} yLabel="Wait (seconds)" fmt={(v: number) => String(v)} hLine={{ value: 600, label: "p90 bar, 600 s" }} marks={MARKS} crossings={[12, 57]} />
          <Legend names={["25th percentile", "Median", "p90"]} />
          <Text>Ringed dots mark where the Tesla (about 12 trips/min) and Uber (about 57 trips/min) assumptions cross each line. Dashed vertical lines mark the two assumptions; see Assumptions.</Text>
        </Section>
      </Section>

      <Section id="assumptions" heading="Assumptions">
        <Text>Neither Uber nor Tesla publishes Austin trip counts, so the two demand levels below are estimates built from sourced inputs, not measurements. They describe weekday 6 to 8 PM, the window the ladder replays, inside the simulated footprint: the 134 sq mi that holds 95% of the RideAustin pool's trip ends. The ladder counts completed trips as requests, so trips per minute and requests per minute are treated as the same. Both estimates are marked on the charts below.</Text>
        <Rows
          rows={[
            { title: "Uber today: about 57 trips/min (range about 49 to 65)", detail: "City of Chicago logged about 238,800 ride-hail trips per weekday in September and October 2026, and 12.3% of weekday trips started from 6 to 8 PM, about 245 per minute. Scaled to Austin by population, that is about 90 per minute using city populations (Austin 1,002,632, Chicago 2,731,585) or about 68 using metro populations (2,620,945 and 9,434,123). Taking Uber's 76% share of US ride-hail trips and the 94.7% of pool pickups inside the footprint gives about 65 per minute by city scaling and about 49 by metro scaling. This assumes Austin has as many ride-hail trips per resident as Chicago." },
            { title: "Tesla today: about 12 trips/min (range about 9 to 14)", detail: "Tesla's Austin fleet is put at about 700 to 833 cars (an unverified insider figure and a community count). Waymo's roughly 4,000 US vehicles do about 500,000 paid rides a week, about 17.9 trips per vehicle per day; if Tesla matches that, its Austin fleet does about 12,500 to 14,900 trips a day. Uber claims standalone AV fleets get about 30% fewer trips per vehicle per day than AVs on Uber (unverified), which lowers the rate to about 13.7 per vehicle per day. Applying Chicago's 12.3% evening share gives about 9.9 to 15.2 trips per minute across Tesla's roughly 690 sq mi Austin area, and about 9 to 14 inside the footprint if Tesla's trips follow the RideAustin geography. Cross-check: Tesla logged 438,000 driverless miles in Austin in the week to October 18, 2026, when its fleet was smaller, which implies a similar order of magnitude." },
            { title: "RideAustin trips stand in for Tesla and Uber trips", detail: "We assume the sampled RideAustin trips are not materially different from trips on Tesla or Uber, in trip length, geography or time pattern." },
            { title: "Roads and speeds", detail: "The simulation assumes cars follow OSRM routes at the OSRM route speeds (speed limits), with no live traffic." },
            { title: "Matching engine", detail: "The simulation uses a fairly simple matching engine: the default dispatch matcher assigns each request as it arrives, with driver assignment queueing on and batching, repositioning, driver reassignments and pooling off." },
            { title: "Minimum service level", detail: "Completion at least 98% and p90 wait at most 600 s (10 minutes). There is no median condition." },
          ]}
        />
        <Text>Read against the ladder, the Tesla assumption of about 12 requests/min falls between the 8 and 16 levels, and the Uber assumption of about 57 falls between the 32 and 64 levels, so Uber's assumed demand is about 4.75 times Tesla's. Interpolated between neighboring levels, Tesla completes about 3.75 trips per online car-hour and Uber about 4.35. The 128 requests/min level, the densest run, is about twice the Uber assumption.</Text>
      </Section>

      <Section id="tesla" heading="Tesla: standalone or on Uber?">
        <Text>This is the business question behind the ladder: how much utilization, trips per car and rider wait a standalone Tesla gives up against Uber's pooled demand, and whether that gap closes as both grow. On the assumed levels, Tesla today runs at about 12 trips/min and Uber at about 57, about 4.75 times as many. The first table compares the two, reading the ladder at those levels by interpolating between neighboring levels. The second table follows the gap as both services grow by the same factor, up to the point where Uber reaches 128 requests/min, the densest level run.</Text>
        <Table
          columns={["Measure", "Tesla, ~12/min", "Uber, ~57/min", "Gap"]}
          rows={[
            ["Utilization", "56.5%", "64.9%", "Uber +8.4 points (about 15% higher relative to Tesla)"],
            ["Trips per online car-hour", "3.75", "4.35", "Uber +0.60 (+16%)"],
            ["Empty-driving share of distance", "24.5%", "20.9%", "Tesla +3.6 points"],
            ["25th-percentile wait", "176 s", "139 s", "Uber 37 s shorter"],
            ["Median wait", "287 s", "255 s", "Uber 32 s shorter"],
            ["p90 wait (held at the 600 s bar)", "588 s", "589 s", "about the same"],
          ]}
        />
        <Table
          columns={["Both services scaled", "Tesla / Uber (requests/min)", "Trips per car-hour, Tesla vs Uber", "Utilization, Tesla vs Uber", "Empty driving, Tesla vs Uber", "Median wait, Tesla vs Uber"]}
          rows={[
            ["Today", "12 / 57", "3.75 vs 4.35 (gap 0.60, 16%)", "56.5% vs 64.9% (8.4 pts)", "24.5% vs 20.9% (3.6 pts)", "287 s vs 255 s (32 s)"],
            ["1.5 times", "18 / 85.5", "3.95 vs 4.44 (gap 0.49, 12%)", "58.9% vs 66.3% (7.4 pts)", "23.5% vs 20.0% (3.5 pts)", "277 s vs 248 s (29 s)"],
            ["Doubled", "24 / 114", "4.05 vs 4.49 (gap 0.44, 11%)", "60.1% vs 66.9% (6.8 pts)", "22.9% vs 19.4% (3.5 pts)", "268 s vs 242 s (27 s)"],
            ["Uber at 128", "27 / 128", "4.09 vs 4.50 (gap 0.42, 10%)", "60.6% vs 67.2% (6.6 pts)", "22.7% vs 19.2% (3.5 pts)", "265 s vs 239 s (26 s)"],
          ]}
        />
        <Text>As both services gain density, the gap in trips per car-hour and in utilization narrows, from 16% to about 10% and from 8.4 to 6.6 points by the time Uber reaches 128 requests/min. Relative to Tesla's own utilization, Uber's lead shrinks from about 15% today to about 11% by then, so the gap narrows but does not close on the ladder. The empty-driving gap stays near 3.5 points, and the median wait gap narrows only modestly, from about 32 s to about 26 s.</Text>
        <Text>Question 4 (standalone app vs pooled network): if Tesla's app holds share s of a pooled market at 128 requests/min, running standalone puts it at 128 \u00d7 s requests/min. The table shows what it gives up relative to having its cars in that pooled network.</Text>
        <Table
          columns={["Tesla's share of pooled demand", "Standalone level", "Trips per car-hour vs pooled", "Utilization vs pooled", "Extra cars online for the same demand", "Median wait at K*"]}
          rows={[
            ["1/2", "64/min", "\u22122.4%", "\u22122.3%", "+2.2%", "254 s vs 239 s"],
            ["1/4", "32/min", "\u22128.0%", "\u22128.8%", "+8.1%", "260 s vs 239 s"],
            ["1/8", "16/min", "\u221213.1%", "\u221213.0%", "+15.7%", "280 s vs 239 s"],
            ["1/16", "8/min", "\u221221.6%", "\u221219.8%", "+30.8%", "296 s vs 239 s"],
            ["1/32", "4/min", "\u221232.6%", "\u221229.8%", "+56.9%", "343 s vs 239 s"],
          ]}
        />
        <NumberedList
          items={[
            "The advantage of joining Uber depends on Tesla's share, not its fleet alone. A standalone app with half of the 128 requests/min demand completes 2.4% fewer trips per online car-hour than the pooled network; with a quarter, 8.0% fewer; with an eighth, 13.1%; with a sixteenth, 21.6%. Utilization is lower by a similar amount: 2.3%, 8.8%, 13.0% and 19.8% at those shares. The smaller the share, the larger the penalty, and the more extra cars the standalone app needs online for the same demand.",
            "Fleet size and demand go together. At the service bar, keeping 700 to 833 cars online takes between 32 and 64 requests/min of demand in a footprint like ours, nearer 64. Tesla's larger 690 sq mi area spreads its demand thinner, which pushes a standalone Tesla further down the ladder, toward the steeper part of the curve.",
            "Uber's 30% claim fits a small standalone share. A 28% gap in trips per car-hour separates 8 and 128 requests/min on our ladder. Uber's figure is trips per vehicle per day, which also depends on hours online, it is unaudited, and it spans all its US partners, so this is a consistency check, not a confirmation.",
            "Waymo, the operator already on Uber in Austin, plans its own app from January 2028, which suggests the choice also turns on things the simulator does not model, such as the customer relationship and platform fees.",
            "Our demand levels cannot yet be mapped to Tesla's or Uber's actual Austin volumes: no public Austin trip counts exist, and RideAustin's 2016-17 data is the only demand source used here.",
          ]}
        />
      </Section>

      <Section id="context" heading="The Austin robotaxi contest">
        <Text>Austin is where the two leading robotaxi strategies run side by side. Waymo has sold rides in Austin only through the Uber app since March 4, 2025, so its cars draw on Uber's pooled demand. Tesla launched its Robotaxi in Austin on June 22, 2025, in its own app, removed in-car safety monitors on January 22, 2026, and has grown its service area to about 690 sq mi. Uber's CEO says AV partners on Uber get about 30% more trips per vehicle per day than first-party deployments (Q3 2026 remarks, November 4, 2026), but Uber gave no data behind the figure, so it is treated here as unverified. Waymo, for its part, plans its own app in Austin from January 2028. Neither Tesla nor Waymo publishes Austin trip counts.</Text>
        <Table
          columns={["", "Tesla Robotaxi", "Waymo"]}
          rows={[
            ["How riders book", "Tesla Robotaxi app only", "Uber app only; own app planned from Jan 2028"],
            ["Public driverless rides since", "Jun 22, 2025 (monitors removed Jan 22, 2026)", "Mar 4, 2025"],
            ["Service area", "About 690 sq mi (trackers' estimate of Tesla's Dec 2, 2026 map)", "130 sq mi (Waymo, Apr 2026); about 149 sq mi (AVwhere, Dec 2026)"],
            ["Fleet in Austin", "About 700 (Kimbal Musk, Dec 2026, unverified) to 833 unsupervised vehicles (community count, Dec 8, 2026)", "300 vehicles (Waymo, Apr 28, 2026); no newer Austin figure"],
            ["Austin trip counts", "None published", "None published (over 500,000 trips a week across 11 US cities)"],
          ]}
        />
        <Text>Zoox, Avride and MOIA are testing in Austin but give no public rides there, so they are left out. Tracker figures are community estimates traced from operators' maps, apps and state registrations; registered vehicles are not necessarily in service.</Text>
      </Section>

      <Section id="efficiency" heading="Fleet efficiency and density">
        <Text>At the smallest fleet that meets the bar, a car in a denser market completes more trips per online hour and spends more of its time carrying riders. Most of the gain comes early: each doubling from 1 to 16 requests/min adds 11% to 32% more trips per car-hour, while each doubling from 16 to 128 adds 2% to 6%.</Text>
        <Section heading="Trips per online car-hour at K*">
          <LadderChart series={TPH} yMin={1.5} yMax={5} ticks={[1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]} yLabel="Trips per online car-hour" fmt={(v: number) => v.toFixed(1)} marks={MARKS} crossings={[12, 57]} />
          <Text>Dash-dot vertical lines mark the assumed Tesla (about 12/min) and Uber (about 57/min) weekday 6 to 8 PM trips per minute in the simulated area; see Assumptions. Steady state. Small dots are replicates at 1 and 2 requests/min; large dots are means. At 1 request/min the three replicates range from 1.75 to 2.33 trips per car-hour, so the lowest level is noisy.</Text>
        </Section>
        <Section heading="Utilization and empty driving at K*">
          <LadderChart series={UTIL} yMin={0} yMax={80} ticks={[0, 20, 40, 60, 80]} yLabel="Percent" fmt={pct} marks={MARKS} crossings={[12, 57]} />
          <Legend names={["Utilization (share of online time on a trip)", "Empty-driving share of distance"]} />
          <Text>Dash-dot vertical lines mark the assumed Tesla (about 12/min) and Uber (about 57/min) trips per minute; see Assumptions. Steady state. Utilization rises from 30.2% at 1 request/min to 67.2% at 128, and the share of distance driven empty falls from 31.2% to 19.2%, because denser demand puts a waiting rider closer to each free car.</Text>
        </Section>
        <Section heading="Every level at K*">
          <Table
            columns={["Requests/min", "K* (shifts)", "Cars online", "Completion", "Cancellation", "Median wait", "p90 wait", "Trips per car-hour", "Utilization"]}
            rows={[
              ["1", "65 (55, 60, 82)", "30", "100.00%", "0.00%", "310 s", "572 s", "2.04", "30.2%"],
              ["2", "98 (101, 95, 98)", "46", "99.58%", "0.42%", "297 s", "588 s", "2.68", "39.8%"],
              ["4", "181", "81", "99.79%", "0.21%", "343 s", "579 s", "3.03", "47.1%"],
              ["8", "284", "135", "99.48%", "0.52%", "296 s", "592 s", "3.53", "53.8%"],
              ["16", "492", "239", "99.74%", "0.26%", "280 s", "585 s", "3.91", "58.4%"],
              ["32", "937", "446", "99.92%", "0.08%", "260 s", "577 s", "4.14", "61.3%"],
              ["64", "1,703", "844", "99.92%", "0.08%", "254 s", "592 s", "4.40", "65.6%"],
              ["128", "3,333", "1,652", "99.95%", "0.05%", "239 s", "584 s", "4.50", "67.2%"],
            ]}
          />
          <Text>K* at 1 and 2 requests/min is the geometric mean of three replicates (individual values in brackets); the 1 request/min replicates spread by 42%. Cars online, trips per online car-hour and utilization are steady state, averaged over replicates. Completion and cancellation are rates of requests. Waits are for completed trips.</Text>
        </Section>
      </Section>

      <Section id="waits" heading="Waits and density">
        <Callout lead="Read waits with care.">At K*, the fleet is shrunk until the p90 wait just meets the 600 s bar, so the p90 sits at 572 to 592 s at every level by construction. At K*, density shows up mainly as fleet efficiency, not as shorter long waits.</Callout>
        <Section heading="Wait percentiles at K*">
          <LadderChart series={WAITS} yMin={0} yMax={700} ticks={[0, 100, 200, 300, 400, 500, 600, 700]} yLabel="Wait (seconds)" fmt={(v: number) => String(v)} hLine={{ value: 600, label: "p90 bar, 600 s" }} marks={MARKS} crossings={[12, 57]} />
          <Legend names={["25th percentile", "Median", "p90"]} />
          <Text>Dash-dot vertical lines mark the assumed Tesla (about 12/min) and Uber (about 57/min) trips per minute; see Assumptions. The p90 is held at the bar, but the bulk of riders still wait less in denser markets. From 1 to 128 requests/min the 25th-percentile wait falls from 209 s to 117 s and the median from 310 s to 239 s, and the share of riders picked up within 5 minutes rises from 47% to 60%. The 4 requests/min level is an outlier (median 343 s), a reminder that each level from 4 up is a single replicate.</Text>
        </Section>
        <Section heading="Waits with matched supply">
          <Text>The fairest wait comparison holds supply per request fixed: the same online car-hours for each trip request at every level. These are dedicated real-road runs at 0.25, 0.28 and 0.32 online car-hours per request, one replicate each, at every level. Low-density rows often miss the 98% completion bar, so their long waits are the waits of the trips that were completed.</Text>
          <Table
            columns={["Online car-hours per request", "Requests/min", "Fleet (shifts)", "Median wait", "p90 wait", "p90 vs 128/min"]}
            rows={[
              ["0.25", "1", "24", "837 s", "1,156 s", "+86%"],
              ["0.25", "2", "54", "988 s", "1,150 s", "+85%"],
              ["0.25", "4", "103", "938 s", "1,143 s", "+84%"],
              ["0.25", "8", "199", "777 s", "1,142 s", "+84%"],
              ["0.25", "16", "384", "583 s", "1,114 s", "+80%"],
              ["0.25", "32", "779", "461 s", "1,109 s", "+79%"],
              ["0.25", "64", "1,621", "300 s", "721 s", "+16%"],
              ["0.25", "128", "3,257", "260 s", "620 s", "baseline"],
              ["0.28", "1", "25", "833 s", "1,092 s", "+121%"],
              ["0.28", "2", "59", "890 s", "1,139 s", "+131%"],
              ["0.28", "4", "116", "848 s", "1,116 s", "+126%"],
              ["0.28", "8", "222", "587 s", "1,087 s", "+120%"],
              ["0.28", "16", "458", "317 s", "725 s", "+47%"],
              ["0.28", "32", "947", "254 s", "560 s", "+14%"],
              ["0.28", "64", "1,885", "205 s", "487 s", "\u22121%"],
              ["0.28", "128", "3,780", "197 s", "493 s", "baseline"],
              ["0.32", "1", "29", "665 s", "1,036 s", "+139%"],
              ["0.32", "2", "71", "609 s", "945 s", "+118%"],
              ["0.32", "4", "141", "647 s", "941 s", "+117%"],
              ["0.32", "8", "271", "332 s", "665 s", "+53%"],
              ["0.32", "16", "536", "233 s", "530 s", "+22%"],
              ["0.32", "32", "1,092", "196 s", "437 s", "+1%"],
              ["0.32", "64", "2,150", "176 s", "414 s", "\u22125%"],
              ["0.32", "128", "4,367", "171 s", "434 s", "baseline"],
            ]}
          />
          <Text>With the same supply per request, waits do fall with density once the fleet can keep up. At 0.28 online car-hours per request, the p90 at 64 requests/min is about the same as at 128 (487 s against 493 s), while 32 is 14% longer and 16 is 47% longer. At the tighter 0.25 target, 64 requests/min is still 16% longer than 128. At the looser 0.32 target, 64 is 5% shorter than 128, and 32 is about the same. Below 8 requests/min the p90 stays above 1,000 s at all three targets, and completion is often well under 98%.</Text>
        </Section>
      </Section>

      <Section id="map" heading="Where the trips are">
        <Text>Every level of the ladder draws its requests from the same pool: 91,097 RideAustin weekday trips requested between 6 and 8 PM, October 2016 to April 2017. The trips cluster downtown and around UT Austin, with a second center at The Domain and a pickup cluster at the airport (AUS). 95% of trip ends fall inside 134 sq mi.</Text>
        <Image src="asset:austin_trips_heatmap.png" alt="Three heatmaps over an OpenStreetMap basemap of Austin: all trip ends, pickups and dropoffs, densest downtown and at UT Austin, with smaller hot spots at The Domain and the airport" ratio="3360/1632" caption="All trip ends, pickups and dropoffs. Color is trip-end density on a log scale, smoothed over about 0.7 km; each panel is scaled to its own maximum. The dashed outline marks the 1 km cells that hold 95.0% of trip ends (134 sq mi). Basemap \u00a9 OpenStreetMap contributors." />
        <Image src="asset:austin_trips_heatmap_single.png" alt="Larger heatmap of all trip ends over Austin with landmarks labelled: Downtown, UT Austin, The Domain and AUS airport" ratio="1615/1734" caption="All trip ends, larger, with the 134 sq mi footprint outlined." />
        <Text>For scale, Waymo's Austin service area is about 130 to 149 sq mi and Tesla's about 690 sq mi. Our footprint is close to Waymo's area and about a fifth of Tesla's.</Text>
      </Section>

      <Section id="question" heading="The question and how we answer it">
        <Text>The audience wants to know how well Tesla can compete with Uber given their different fleet sizes, and how much Tesla would gain by putting its cars on Uber's network instead of running a standalone app. The simulator answers the part of that question that comes from demand density: how many trips a car completes per hour, how much of its time it spends carrying riders, and how long riders wait, as the number of trip requests per minute grows over the same city.</Text>
        <Rows
          rows={[
            { title: "Current Tesla vs current Uber", detail: "The comparison uses the assumed levels in Assumptions: Tesla about 12 trips/min and Uber about 57, weekday 6 to 8 PM in the simulated footprint. Values at those levels are read off the ladder by interpolating linearly in log2 of demand between the ladder levels on either side, the same way the charts mark them." },
            { title: "The gap as density rises", detail: "To see how the gap changes, both assumed levels are scaled up by the same factor, which keeps Uber's demand at about 4.75 times Tesla's, and the ladder is read at the scaled levels." },
            { title: "Standalone vs pooled", detail: "Read off the same ladder. An app holding share s of a market of D requests per minute runs on its own at s \u00d7 D; pooled into one network, its cars draw on all D. With D at 128 requests/min, the densest level run, a quarter share sits at 32 requests/min." },
            { title: "What it leaves out", detail: "Price, brand, platform fees, how riders choose an app, differences between Tesla and Waymo cars, and the size of each operator's service area. All cars in a run are identical and dispatched by one matcher." },
          ]}
        />
      </Section>

      <Section id="setup" heading="Setup">
        <Rows
          rows={[
            { title: "Simulator", detail: "A Go simulator that replays trip requests against a fleet of cars and records who is picked up, how long they wait and how each car spends its time." },
            { title: "Demand ladder", detail: "Eight levels over the same 2-hour evening window and area: 1, 2, 4, 8, 16, 32, 64 and 128 trip requests per minute (120 to 15,360 requests). Levels are nested random draws from the 91,097-trip pool, so each level contains the one below it. RideAustin itself averaged about 6.3 requests per minute in this window (91,097 trips over 120 weekdays of 120 minutes), close to the 8 requests/min level." },
            { title: "Roads", detail: "Every run uses real-road routing: OSRM v26.11.0 on an Austin extract of OpenStreetMap dated November 4, 2026." },
            { title: "Service bar", detail: "Completion at least 98% and p90 wait at most 600 s (10 minutes). There is no median condition." },
            { title: "K*", detail: "The smallest fleet that meets the service bar, found by search to within max(2 cars, 2%). It counts car shifts available during the run. Cars come online gradually, so only about half are online at once: at 128 requests/min, 3,333 shifts give about 1,652 cars online. For comparison with Tesla's and Waymo's vehicle counts, use cars online." },
            { title: "Replicates", detail: "Three independent draws at 1 and 2 requests/min, one at each level from 4 to 128. All 12 searches converged, and p90 wait was the binding limit at every level." },
            { title: "Steady state", detail: "From the first request plus 1,200 s to the last request, skipping the ramp-up. Headline efficiency figures use steady state." },
          ]}
        />
      </Section>

      <Section id="directional" heading="Findings from the real-road reruns">
        <Text>These three studies were rerun on December 20 on the same real-road ladder as the results above: OSRM routing, replicate 0, reassignment off unless the study is about reassignment, and the current service bar of completion at least 98% and p90 wait at most 600 s. Each study starts from the December 16 K* fleet at that level, rerun one at a time so the comparison uses the same reference.</Text>
        <BulletList
          items={[
            "Fleet size around K*: below it, service collapses. At half of K*, completion is 90.8% at 1 request/min and 58% to 77% from 2 to 128 requests/min, and the p90 wait is 1,080 to 1,184 s, well past the 600 s bar. Above it, completion stays at 99.8% or more while waits fall and utilization drops. At 128 requests/min, twice K* cuts the median wait from 239 s to 104 s and utilization from 67.2% to 37.1%. At 1 request/min, twice K* cuts the median wait from 312 s to 219 s and utilization from 35.1% to 18.1%.",
            "Batching windows did not improve service. Completion moved by at most 0.31 percentage points. A 60 s window raised the median wait at seven of the eight levels, by 8 to 41 s, and lowered it by 8 s only at 4 requests/min. Some windows missed the bar through the p90, including every window at 2 requests/min. Batching did make the matcher cheaper, by about 1.7 to 9.9 times against a 0 s window.",
            "Driver reassignments mostly change the tail of the wait, not supply efficiency. At 1 request/min both reassignment modes give a p90 of 672 s, against 548 s with reassignment off, and neither mode meets the bar there. At 1 and 2 requests/min, new car only gives the same results as re-decide all. From 16 requests/min up, re-decide all has the lowest p90. Utilization and trips per online car-hour change by less than 1 percentage point and by a few hundredths of a trip between modes. At 128 requests/min, matcher CPU was 289 s with re-decide all, 90 s with new car only and 87 s with reassignment off.",
          ]}
        />
      </Section>

      <Section id="gaps" heading="Data gaps and next runs">
        <BulletList
          items={[
            "Replicates: two more replicates were run at each level. Across the replicates now available, K* spreads by 39% at 1 request/min and 35% at 2, by 24% at 4 and 17% at 8, and by 4% to 5% from 16 to 128. The ladder above still uses the original replicates, so the low levels remain the noisy ones.",
            "Fixed supply per request: dedicated runs at 0.25, 0.28 and 0.32 online car-hours per request are now in the waits section. They are single replicates, so they do not add error bands.",
            "Mixed fleets: a run where a subset of cars stands for Tesla inside the pooled network, at several shares, would measure the gain to Tesla's cars directly.",
            "Service area: spreading the same demand over a larger area, closer to Tesla's 690 sq mi, would show how much area dilutes density.",
            "Real demand levels: a sourced Austin trip count for Uber, Lyft, Tesla or Waymo would let the report place each operator on the ladder. None was found.",
          ]}
        />
      </Section>

      <Section id="caveats" heading="Caveats and method notes">
        <BulletList
          items={[
            "Descriptive only, with no significance claims.",
            "Demand is RideAustin's completed weekday trips from 2016-17, 6 to 8 PM. Canceled and unfilled requests are not in the data, and denser levels are built by drawing more trips from the same pool, so the geography and time pattern stay fixed while the rate changes.",
            "The levels are nested draws, so they are not independent of each other.",
            "K* is resolved to within max(2 cars, 2%); differences of about 2% or less are not resolved. It also depends on the service bar, the ramped supply and the 2-hour window.",
            "Trips per online car-hour depends on trip length as well as density. Steady-state values skip the ramp-up and run higher than full-window values.",
            "Values at the assumed Tesla and Uber levels, and at the scaled levels used to follow the gap, interpolate linearly in log2 of demand between the two ladder levels on either side, and rely on single replicates from 4 requests/min up.",
            "Matched-supply wait comparisons now use dedicated fixed-supply runs, one replicate at each level and target.",
            "The Tesla and Uber positions on the ladder are assumptions (about 12 and about 57 trips/min), not measured Austin demand. The 128 requests/min level is simply the densest level run.",
            "Tesla and Waymo figures come from company statements and community trackers as dated above; tracker fleet counts and service areas are estimates, and Uber's 30% figure is unaudited.",
            "All runs: OSRM real roads, reassignment off, default dispatch matcher, pooling off. Utilization, cars online and trips per car-hour for the K* runs were computed from each run's event log with the repository's density metrics script.",
            "The December 20 reruns use the same setup, except the driver-reassignment study, which turns driver reassignments on, and the driver-assignment-queueing study, which turns driver assignment queueing off. Batching and driver reassignment timings were measured one run at a time. Fleet-size and driver-assignment-queueing timings were not.",
            "Driver repositioning was not rerun on the rate ladder. Its row still describes earlier real-road holdout runs.",
          ]}
        />
      </Section>
      <Section id="matching" heading="Supply/demand matching technology (Question 3)">
        <Section heading="How much does matching technology matter? (64 requests/min)">
          <Text>How much does matching technology matter for supply efficiency and rider waits? On the same 1,532 shifts and 7,680 requests at 64 requests/min (replicate 0, OSRM, full run), the charts and table below compare three configurations: (1) the baseline dispatch matcher with driver assignment queueing on and no other improvements; (2) the same matcher with all permitted improvements enabled (driver assignment queueing, tuned supply repositioning, and 20 s batch assignment, keeping driver reassignments off); and (3) a replay-verified perfect-foresight schedule from an offline solver (proven lower bound, not a proven optimum).</Text>
          <MatchingComparisonChart
            ariaLabel="Supply efficiency across three matching configurations at 64 requests per minute"
            panels={[
              { title: "Utilization (%)", sub: "Share of online time on trip", values: [58.9, 59.6, 61.7], yMin: 0, yMax: 75, ticks: [0, 25, 50, 75], fmt: (v: number) => v.toFixed(1) + "%" },
              { title: "Trips / online car-hour", sub: "Completed trips / online hours", values: [3.96, 4.01, 4.21], yMin: 0, yMax: 5.0, ticks: [0, 1, 2, 3, 4, 5], fmt: (v: number) => v.toFixed(2) },
              { title: "Empty-driving share (%)", sub: "Share of km without a rider", values: [24.0, 23.2, 26.5], yMin: 0, yMax: 35, ticks: [0, 10, 20, 30], fmt: (v: number) => v.toFixed(1) + "%" },
            ]}
          />
          <MatchingComparisonChart
            ariaLabel="Rider wait times and completion across three matching configurations at 64 requests per minute"
            panels={[
              { title: "Median wait (s)", sub: "Lower is better", values: [409, 349, 97], yMin: 0, yMax: 500, ticks: [0, 100, 200, 300, 400, 500], fmt: (v: number) => Math.round(v) + " s" },
              { title: "p90 wait (s)", sub: "Service bar: \u2264 600 s", values: [1014, 881, 463], yMin: 0, yMax: 1200, ticks: [0, 300, 600, 900, 1200], fmt: (v: number) => Math.round(v).toLocaleString() + " s", hLine: { value: 600, label: "bar: 600 s" } },
              { title: "Completion rate (%)", sub: "Service bar: \u2265 98%", values: [98.22, 98.20, 98.58], yMin: 95, yMax: 100, ticks: [95, 96, 97, 98, 99, 100], fmt: (v: number) => v.toFixed(2) + "%", hLine: { value: 98, label: "bar: 98%" } },
            ]}
          />
          <Table
            columns={["Measure", "Baseline + driver assignment queueing", "Matcher + all improvements", "Perfect-foresight schedule*"]}
            rows={[
              ["Completion rate", "98.22%", "98.20%", "98.58%"],
              ["Cancellation rate", "1.78%", "1.80%", "1.42%"],
              ["Median wait", "409 s", "349 s", "97 s"],
              ["p90 wait", "1,014 s", "881 s", "463 s"],
              ["Meets service bar", "no", "no", "yes"],
              ["Utilization", "58.9%", "59.6%", "61.7%"],
              ["Trips per online car-hour", "3.96", "4.01", "4.21"],
              ["Empty-driving share of distance", "24.0%", "23.2%", "26.5%"],
            ]}
          />
          <Text>Completion counts: baseline + driver assignment queueing 7,543 of 7,680 requests (137 canceled); matcher + all improvements 7,542 of 7,680 (138 canceled); perfect-foresight schedule 7,571 of 7,680 (109 unserved). The 1,532 shifts are fewer than this level's K* of 1,703 shifts, which is why neither online matcher meets the 600 s p90 bar here. These figures cover the full run, using realized online car-hours for all three. *Perfect foresight is a replay-verified feasible schedule (proven lower bound; proven upper bound 100.00%, gap up to 1.42% / 109 requests), not a deployable matcher.</Text>
          <Text>On supply efficiency, the gap between the baseline matcher with driver assignment queueing and the perfect-foresight schedule is small: utilization rises from 58.9% to 61.7% (+2.8 percentage points), trips per online car-hour from 3.96 to 4.21 (+0.25, or +6.4%), and completion rate from 98.22% to 98.58% (+0.36 points), while the empty-driving share of distance is actually higher under perfect foresight (26.5% vs 24.0%, +2.5 points) because it repositions cars further to serve riders faster. On rider wait times, however, the gap is large: median wait drops from 409 s to 97 s (-312 s, or -76%) and p90 wait drops from 1,014 s to 463 s (-551 s, or -54%), clearing the 600 s bar. Turning on tuned supply repositioning and 20 s batch assignment closes part of the wait gap (median 349 s, p90 881 s) and nudges efficiency up (59.6% utilization, 4.01 trips per online car-hour, 23.2% empty-driving share).</Text>
        </Section>
        <Text>Across the individual feature studies below, driver assignment queueing, batching and driver reassignments are from the December 20 real-road reruns at each level's K* fleet. Driver repositioning was not part of that ladder rerun and comes from earlier real-road holdout runs (and from the 64 requests/min combined run above).</Text>
        <Table
          columns={["Feature", "Change in supply efficiency", "Change in rider wait times", "Evidence"]}
          rows={[
            ["Driver assignment queueing", "Turning it off left no level meeting the bar. From 8 requests/min up, completion fell from about 99.5% to 82% to 93%, and steady-state utilization fell by 7 to 16 points (at 128 requests/min, from 67.2% to 50.9%). Not marginal.", "The median wait rose at every level except 1 request/min, where it stayed about the same (312 s to 311 s). At 128 requests/min it rose from 239 s to 630 s, and the p90 rose from 584 s to 1,085 s.", "Real-road rerun on the December 16 rate ladder, driver assignment queueing off against the default on, at each level's K* fleet."],
            ["Batching", "Steady-state utilization moved by at most 1.0 percentage point for windows of 5 to 60 s, and by at most 0.7 points from 4 requests/min up. Marginal.", "A 60 s window raised the median wait at seven of eight levels, by 8 to 41 s, and lowered it by 8 s at 4 requests/min. Some windows missed the p90 bar.", "Real-road rerun on the rate ladder, windows of 5, 10, 20, 30 and 60 s against 0 s, at each level's K* fleet, replicate 0."],
            ["Driver reassignments", "Utilization and trips per online car-hour changed by less than 1 percentage point and by a few hundredths of a trip between re-decide all, new car only, and off. Marginal for efficiency.", "The p90 changed more than the median. At 1 request/min both reassignment modes give a p90 of 672 s, against 548 s with driver reassignments off. From 16 requests/min up, re-decide all has the lowest p90.", "Real-road rerun on the rate ladder, re-decide all and new car only against driver reassignments off, at each level's K* fleet."],
            ["Driver repositioning", "Utilization changed by \u22120.15 to +0.01 percentage points on holdout sets, while empty-driving share rose (evening peak: 23.1% to 29.1%). Combined with 20 s batching at 64 requests/min (1,532 shifts), utilization rose from 58.9% to 59.6%.", "Median wait fell by 4 to 41 s and p90 wait by 26 to 62 s across three holdout sets. Combined with 20 s batching at 64 requests/min (1,532 shifts), median wait fell from 409 s to 349 s and p90 from 1,014 s to 881 s.", "OSRM real-road runs on 1,000-request holdout sets (one run per set) and the 64 requests/min 1,532-shift serial OSRM run above."],
          ]}
        />
        <Section heading="Perfect-foresight schedule at 64 requests/min">
          <Text>The perfect-foresight schedule above comes from an offline solver that scheduled the same 1,532 shifts and 7,680 requests as the online matchers on the 64 requests/min replicate 0 run, with the same OSRM travel times, knowing every request in advance (perfect foresight). The schedule was replayed against those travel times and the shift rules. It is a feasible schedule, so the trips it completes (98.58%, or 7,571 of 7,680 requests) are a proven lower bound on what the best schedule can complete. It is not a proven optimum: the proven upper bound is all 7,680 requests (100.00%), so the best schedule could complete up to 109 more requests (1.42%). It is a reference for what better matching could achieve with these same cars, not a deployable matcher. The solver caps every wait at 750 s, and its p90 limit was 600 s.</Text>
          <Text>Online hours: all three configurations count each shift from its start until it goes offline, and a car still finishing an assigned trip or pickup at its scheduled end stays online until it is free. On that basis the perfect-foresight schedule has 1,797 online car-hours, the matcher with all improvements has 1,880, and the baseline matcher with driver assignment queueing has 1,905. The gap comes from the schedules. The baseline matcher leaves cars busy past their scheduled end for longer in total: 284 car-hours past scheduled ends, against 171 for the perfect-foresight schedule. In the other direction, the online matcher runs stop once every request is resolved, taking cars offline slightly before their scheduled end (44 cars and about 5 car-hours in the baseline run). Utilization and trips per online car-hour use these realized online hours for all three configurations, over the full run.</Text>
        </Section>
        <BulletList
          items={[
            "Once driver assignment queueing is on, supply efficiency is already close to the perfect-foresight reference (58.9% vs 61.7% utilization and 3.96 vs 4.21 trips per online car-hour at 64 requests/min on 1,532 shifts), whereas rider wait times still have a large gap (median 409 s vs 97 s; p90 1,014 s vs 463 s).",
            "Driver assignment queueing is the one feature that is far from marginal, and the real-road rerun shows the effect holds. With it off, no level meets the service bar.",
            "Supply efficiency barely moves with batching or repositioning alone; combining tuned repositioning with 20 s batching trims waits substantially at 64 requests/min (median 409 s to 349 s, p90 1,014 s to 881 s).",
            "Driver reassignments change waits at the low-density end and change supply efficiency very little.",
          ]}
        />
      </Section>
    </Page>
  );
}


