# Dispatch matcher

A supply-aware matching hook. It ranks cars by a dollar objective (rider wait at `rider_value_per_hour` plus deadhead at a driver rate scaled by local supply), spends a routing call only when its bounded gain beats its cost (`routing_call_cost` dollars per uncached leg), and can forward-dispatch a request to a busy car that frees up near the pickup.

Select it in the settings file and point it at a config:

```toml
[hooks]
matching = "dispatch"
matching_config = "dispatch.toml"   # optional; a [dispatch] table, defaults when unset
```

`rhs` and `rhs-sweep` import the package, so no extra binary is needed. The run also writes `matcher_summary.json`, `dispatch_config.json` and `dispatch_decisions.csv`, and adds `matcher_config_sha256` to `run_metadata.csv`.

- Design, settings and outputs: [docs/spec.md](docs/spec.md)
- Tests: [docs/test_specs.md](docs/test_specs.md); run them with `go test ./matchers/dispatch/...`

Supply repositioning, **off by default; opt in with `reposition_enabled = true`** in the `[dispatch]` table. When it is on, the other reposition settings are the tuned settings, and the matcher also sends idle cars toward zones short of supply. With the default, dispatch keeps the earlier outputs and config hash. It uses a zone gap built from past requests only, and the same rider-wait and supply-scaled driver dollars it uses for pickups. Repositioning runs on the existing matcher calls and adds `reposition_decisions` to `matcher_summary.json` and a `reposition_decisions.csv` file. Pair it with the `simple` driver behavior, because `return_to_origin` drives home after every arrival. See [docs/spec.md](docs/spec.md#repositioning).

Batch assignment, **off by default; opt in with `batch_assignment_enabled = true`** in the `[dispatch]` table, together with the core `batch_matching_interval_seconds` (the batch window). When it is on, requests wait for the next tick and are assigned jointly, minimizing their total J with the Hungarian algorithm under the same routing-call gating. Reassignment and repositioning then run on the same tick. It adds batch fields to `matcher_summary.json` and a `batch_ticks.csv` file. See [docs/spec.md](docs/spec.md#batch-assignment).

Results comparing this matcher with other matchers are internal only.
