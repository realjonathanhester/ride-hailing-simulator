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

Results comparing this matcher with other matchers are internal only.
