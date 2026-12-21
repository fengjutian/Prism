# Runtime observability

- Import `grafana-runtime-dashboard.json` and select the Prometheus datasource.
- Load `prometheus-alerts.yaml` through Prometheus `rule_files` or your rule operator.
- The queries assume OpenTelemetry's Prometheus translation (`agent.runtime.events` becomes
  `agent_runtime_events_total`, and `agent.runtime.duration_ms` becomes
  `agent_runtime_duration_ms_*`). Adjust the prefix if the collector adds one.
