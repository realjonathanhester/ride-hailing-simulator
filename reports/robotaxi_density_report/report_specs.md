# report_specs.md

This file is enough for a bot to recreate the robotaxi density report. The finished page source is `robotaxi-report.canvas.tsx` in this folder. Publish that source as the canvas titled "Robotaxi density economics in Austin: standalone app vs Uber's pooled demand". Do not change the numbers in the source unless a check against the data below fails.

Live page: https://cursor.com/canvas/store-eac38ae1-bb87-4679-b576-12f903de56a9/7e13b6fe-a9ec-48b9-9fc2-94f4ea40a68a

The live page was last edited before the December 20 real-road reruns were written in. The source in this folder is the updated report. If the live page still says "straight-line", "Not measured yet", or "underway", replace its source with `robotaxi-report.canvas.tsx`.

## What the report is for

The audience wants to know how well Tesla can compete with Uber given different fleet sizes, and how much Tesla would gain by putting its cars on Uber's network instead of running a standalone app. The report answers the density part of that question. It opens with a summary, then the charts, then the assumptions that place Tesla at about 12 trips per minute and Uber at about 57.

Jason Calacanis's public posts on Uber and autonomous vehicles were used as a reading check before the specs were written. What he would flag as important is utilization, trips per car, the gap between a standalone app and a pooled network, and whether that gap closes as density rises. What he would skip is matcher CPU detail and provenance hashes. Those stay in the later sections and in the source notes, not in the summary.

## Page shape

- One canvas module, imports only from `grok/canvas`.
- `Page` width `column`.
- Title and summary are on the `Page` element in the source.
- A table of contents links the sections by id.
- Charts are inline SVG components named `LadderChart`. They plot the eight demand levels on a log2 axis, mark the Tesla and Uber assumptions with dash-dot vertical lines, and label the crossings.
- Two heatmap images are referenced as `asset:austin_trips_heatmap.png` and `asset:austin_trips_heatmap_single.png`. Keep those asset references. Do not replace them with file paths.

## Section order

1. Summary
2. Charts: trips per online car-hour, utilization and empty driving, wait percentiles
3. Assumptions
4. Tesla: standalone or on Uber?
5. The Austin robotaxi contest
6. Fleet efficiency and density
7. Waits and density, including "Waits with matched supply"
8. Where the trips are
9. The question and how we answer it
10. Setup
11. Findings from the real-road reruns
12. Data gaps and next runs
13. Caveats and method notes
14. Additional efficiency from matching improvements

## Data the numbers must match

All simulation results use OSRM real roads. Demand is trip requests per minute on the doubling ladder 1, 2, 4, 8, 16, 32, 64, 128. The service bar is completion at least 98% and p90 wait at most 600 s, with no median condition. Reassignment is off unless the study is about reassignment. Completion and cancellation are rates, as a percent of requests.

Main ladder, December 16, 2026, repository `reports/insights_data/density_ladder_osrm_rates` (PR #74, commit 5c5a080):

- K* shifts, replicate 0, except 1 and 2 requests/min which are the geometric mean of three replicates: 65 (55, 60, 82), 98 (101, 95, 98), 181, 284, 492, 937, 1,703, 3,333.
- Steady-state trips per online car-hour: 2.04, 2.68, 3.03, 3.53, 3.91, 4.14, 4.40, 4.50.
- Steady-state utilization: 30.2%, 39.8%, 47.1%, 53.8%, 58.4%, 61.3%, 65.6%, 67.2%.
- The headline comparison reads this ladder at about 12 and about 57 requests/min by linear interpolation in log2 of demand. Tesla utilization 56.5%, Uber 64.9%, gap 8.4 points. Trips per online car-hour 3.75 against 4.35, gap 0.60 or 16%.

Extra replicates and fixed supply, December 20, 2026, `reports/insights_data/density_ladder_osrm_rates_replicates_and_fixed_supply` (PR #75, open when this file was written):

- K* spread across available replicates: 39.3% at 1 request/min, 34.5% at 2, 24.4% at 4, 16.9% at 8, and 3.9% to 5.4% from 16 to 128.
- The displayed ladder still uses the original replicates.
- Fixed supply per request at 0.25, 0.28 and 0.32 online car-hours per request, replicate 0, is the table in "Waits with matched supply".
- At 0.28, p90 is 725 s at 16, 560 s at 32, 487 s at 64, and 493 s at 128. Relative to 128: +47%, +14%, and -1%.
- At 0.25, p90 at 64 is 721 s against 620 s at 128, +16%.
- At 0.32, p90 at 64 is 414 s against 434 s at 128, -5%, and 32 is 437 s, +1%.
- Below 8 requests/min the p90 stays above 1,000 s at all three targets.

Four real-road reruns, December 20, 2026, `reports/insights_data/osrm_reruns_of_four_report_studies` (PR #76, open when this file was written):

1. Fleet size around K*. At half of K*, completion is 90.8% at 1 request/min and 58% to 77% from 2 to 128, with p90 waits of 1,080 to 1,184 s. At twice K*, completion is 99.8% or more. At 128 requests/min, twice K* cuts the median wait from 239 s to 104 s and utilization from 67.2% to 37.1%. At 1 request/min, twice K* cuts the median wait from 312 s to 219 s and utilization from 35.1% to 18.1%.
2. Batching windows. Completion moved by at most 0.31 percentage points. Steady-state utilization moved by at most 1.0 percentage point, and by at most 0.7 points from 4 requests/min up. A 60 s window raised the median wait at seven of eight levels, by 8 to 41 s, and lowered it by 8 s at 4 requests/min. Matcher CPU fell by about 1.7 to 9.9 times against a 0 s window.
3. Reassignment modes. At 1 request/min both reassignment modes give a p90 of 672 s, against 548 s with reassignment off. At 1 and 2 requests/min, new car only matches re-decide all. From 16 requests/min up, re-decide all has the lowest p90. Utilization changes by less than 1 percentage point between modes.
4. Forward dispatch off against on. With forward dispatch off, no level meets the bar. From 8 requests/min up, completion falls to 82% to 93%. Steady-state utilization falls by 7 to 16 points. At 128 requests/min, utilization falls from 67.2% to 50.9%, the median wait rises from 239 s to 630 s, and the p90 rises from 584 s to 1,085 s. At 1 request/min the median wait stays about the same, 312 s to 311 s.

Driver repositioning was not rerun on the rate ladder. Its row still describes earlier real-road holdout runs on 1,000-request sets, reassignment on.

## Checks before calling the report done

- The page contains no "straight-line" or "straight line".
- The driver reassignments row does not say "Not measured yet" or "underway".
- The directional section is titled "Findings from the real-road reruns" and uses the December 20 numbers above.
- Mixed fleets and the larger service area stay in "Data gaps and next runs". The stretched service-area run was not approved. The service-area question was skipped, so do not add a stretched-area result.
- Do not send the code to Jonathan for review. The software engineer opens the pull request with a written summary ending "Written by software engineer". The technical program manager reviews and merges it. Tell Jonathan only after the report and this specs file have landed.

## Pull request

Repository: https://github.com/realjonathanhester/ride-hailing-simulator

Put both files under `reports/robotaxi_density_report/`:

- `reports/robotaxi_density_report/robotaxi-report.canvas.tsx`
- `reports/robotaxi_density_report/report_specs.md`

Open a pull request from a new branch. Do not commit to main. Delete the branch after the pull request is merged or abandoned. PRs #75 and #76 hold the input data and were still open and unreviewed when this file was written. The report pull request can cite them; it does not need to merge them first, because the numbers above were read from the result files and the open pull request diffs.
