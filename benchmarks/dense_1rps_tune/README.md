# dense_1rps_tune (internal)

A high-density tune set: 3,600 requests in a 3,600 s window, about one request per second. It is an internal simulation fixture, not a public benchmark, and results from it are not for public claims.

Rebuild from the repo root (standard library only, deterministic):

```sh
python3 benchmarks/build_dense_set.py \
  --source benchmarks/austin_weekday_10k \
  --out benchmarks --fleet 1035
```

Other fleet sizes and supply placements: `--supply-only FILE --fleet N --seed S` writes just a supply CSV.

## Requests

- **Source and selection.** The chunk is the densest contiguous run of 3,600 trips in `austin_weekday_10k`, in time order: the one with the shortest span between its first and last `requested_at` (ties go to the earliest). It is trips 6,193 to 9,792 (0-based) of the source, from 18:37:33 to 23:40:45 local, a span of 18,192 s. The next-best choice, the 3,600 trips starting at 18:00 to match `peak_under_tune`, spans 18,436 s (1.3% longer), so the densest chunk covers the evening peak and the evening after it, at essentially the same density.
- **Rescaling.** Timestamps are mapped linearly into a 3,600 s window, `new = base + floor((old − first) × 3600 / (last − first + 1))`, so order and relative gaps are kept (the source gaps shrink by about 5.05×) and the first request is at `base` and the last at `base + 3599`. `base` is 1767830400 (2026-01-07 18:00 America/Chicago), the window start of `peak_under_tune`. Origins, destinations, seats, request IDs, categories and `source_requested_at_local` are unchanged.
- **Deadlines.** The request deadline columns are empty, as in every other set. The settings give the same 300 s assignment and 1,200 s pickup deadlines as for `peak_under_tune`.
- The trips keep their real time-of-day spatial pattern, but it is compressed: the window plays about five hours of evening demand in one hour, so the mix of places changes about five times faster than in real time.

## Supply

`supply.csv` is the smallest fleet that meets `peak_under_tune`'s bar on straight-line routing with the dispatch defaults (immediate matching, repositioning and batching off): at least 99.5% completed (3,582 of 3,600), median wait at most 224 s and p90 at most 550 s. That is **1,035 cars** (seed 20161001). The search and every probe are in the pull request that added this set.

- All cars are online from `window_start` until `window_end` plus a 3,600 s finish buffer. There is no ramp, so utilization is diluted at the start and the end of the window.
- Each car starts at the origin of a distinct trip of the chunk, drawn with a seeded generator, so the starting spread follows the demand. A different seed moves the same fleet size to different places.
- The bar was met at 1,035 with no margin on completion (exactly 3,582), and 1,031 to 1,034 miss it by two trips. Treat the fleet size as sitting on the edge.

`supply_ramped.csv` and `ramp_stats.json` are opt-in files from `python3 benchmarks/ramp_supply.py --set benchmarks/dense_1rps_tune` (edge-only, seed 20161001). All cars are already online at the first request, so only the tail changes (2,070 to 1,130 car-hours). With the dispatch matcher `trips.csv` is byte-identical to the canonical run's (3,582 completed, median 76 s, p90 537 s) and full-run utilization rises from 0.303 to 0.494.
