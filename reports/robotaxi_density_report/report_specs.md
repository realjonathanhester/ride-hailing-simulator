# Robotaxi density report: specification

Brief for an agent to independently build a report with the same goals, then check its results against ours. It gives the research questions and method, not our results.

## Research questions

1. How do today's standalone Tesla and today's Uber in Austin compare on utilization, trips per online car-hour, empty driving and rider waits?
2. Does that gap shrink as both gain density, and by how much?
3. How much does supply/demand matching technology change supply efficiency and waits? ie. how might more mature matching technology improve the metrics
4. How much does a standalone app give up against a pooled network, by its share of demand?

## Matcher building blocks

We assume the building blocks of a matcher are:

1. **Match requests with the nearest car.** Each request is assigned to the nearest available car.
2. **Driver assignment queueing.** A car that is still finishing its current trip can be assigned its next request, which waits in its queue until that trip ends.
3. **Driver reassignment.** A request that is already assigned can be moved to a different car before pickup, when that car would serve it better.
4. **Driver open state movement.** A car that is online with no assigned request (open) is moved toward an area short of cars. This is repositioning.

## Method

- **Demand:** RideAustin open data, 2016-17, weekday trips starting 6 to 8 PM (91,097 trips), standing in for Tesla and Uber trips. Footprint: the smallest set of 1 km cells holding 95% of trip ends, about 134 sq mi.
- **Simulator:** the Go simulator in https://github.com/realjonathanhester/ride-hailing-simulator, routing on real roads with OSRM at route speeds, no live traffic.
- **Matcher:** default dispatch, assigning each request on arrival. Driver assignment queueing on; batching, repositioning, reassignment and pooling off, except where a study varies one of them.
- **Service bar:** completion at least 98% and p90 wait at most 600 s.
- **K\*:** smallest fleet meeting the bar, searched to within max(2 cars, 2%). Report cars online as well as shifts.
- **Steady state:** from the first request plus 1,200 s to the last request.

## Experiments

1. **Density ladder:** 1, 2, 4, 8, 16, 32, 64, 128 and 256 requests/min, nested random draws from the pool. Find K\* at each level; three replicates at 1 and 2 requests/min, one from 4 to 256. Record completion and cancellation rates, wait percentiles, trips per online car-hour, utilization, empty-driving share and cars online.
2. **Replicates:** two more at every level, to measure variation between draws.
3. **Fixed supply:** at every level, fleets at about 0.25, 0.28 and 0.32 online car-hours per request, to compare waits at equal supply.
4. **Fleet around K\*:** half and twice K\* at every level.
5. **Matching studies,** at each level's K\*: batching windows of 0 to 60 s; reassignment modes re-decide all, new car only and off; driver assignment queueing off against on.
6. **Three-way matching comparison and perfect-foresight bound,** at 64 requests/min, replicate 0, with the 1,532-shift fleet: compare (1) the baseline matcher with driver assignment queueing on and no other improvements, (2) the matcher with all permitted improvements enabled (driver assignment queueing, tuned supply repositioning, and 20 s batch assignment; driver reassignments off), and (3) an offline perfect-foresight solver scheduling the same shifts and requests with the same OSRM travel times, knowing every request in advance. Replay the offline schedule against those travel times. It is a feasible schedule, so it is a proven lower bound on what the best schedule can complete, not a proven optimum, and it is a reference for what better matching could achieve with the same cars, not a deployable matcher. Compare completion rate, median and p90 wait, utilization, trips per online car-hour and empty-driving share across all three over the full run, counting realized online time the same way: a car still finishing an assigned trip or pickup at its scheduled end stays online until it is free.

## Tesla and Uber demand estimates

Neither publishes Austin trip counts. Estimate weekday 6 to 8 PM trips per minute in the footprint, with ranges and sources.

- **Uber:** Chicago ride-hail trips scaled to Austin by population, times the evening share, Uber's US ride-hail share, and the footprint's share of trips.
- **Tesla:** Austin fleet count times a trips-per-vehicle-per-day rate from Waymo, adjusted for Uber's claim about standalone AV fleets, times the evening share and the footprint share.

## Comparisons

- Read the ladder at the assumed Tesla and Uber levels by linear interpolation in log2 of demand.
- Scale both levels by the same factor, up to where Uber reaches the densest level, to follow the gap.
- Standalone against pooled: an app with share s of a pooled market of 256 requests/min runs standalone at 256 × s. Compare trips per car-hour, utilization and cars online.

## Report contents

We wish to make the report palatable to human reading by including good visuals (heatmaps, graphs, etc.) that are well labeled.

The report must make clear from the beginning that the volumes are estimated or inferred from public data, and that the metrics are derived from cars serving trip requests in a virtual environment using OSRM-based routing.

The final report format is PDF.

## Checking our work

Build the report without reading ours. Then compare it with `reports/robotaxi_density_report/robotaxi-report.canvas.tsx` and explain any difference in method or numbers.
