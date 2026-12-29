# Deployed dev public baseline — 2026-12-29

Measured from a local Playwright Chromium run (browser 161.0.8219.4,
1280×800) against the existing deployed dev app using the read-only public
journey only. The deployed commit revision, Azure region, authenticated
journeys and Azure/Cosmos telemetry were unavailable and are explicitly
unverified; no location claim is inferred. The run used the benchmark harness
in `apps/web-perf` (`PERF_REPETITIONS=3`, `PERF_IDLE_WAIT_MS=60000`).

Key measured observations from the sanitized report:

- Cold-cache public landing: FCP/LCP p95 ~5.3 s and shell/content p95 ~5.5 s
  with 196 requests and ~691 KB transferred.
- Warm-cache public landing: median FCP ~620 ms and 92.3% cache hits, but one
  warm sample spiked to ~5.0 s; `/api/session` took ~4.6 s in that sample while
  the other warm API samples were ~164–210 ms. Warm p95 is flagged as a
  small-sample descriptive metric.
- Every cold public load fetched seven remote `remoteEntry.json` files plus
  shell/federation metadata before completing startup.
- No authenticated dashboard/API or Cosmos RU/cold-start measurements were
  captured; those remain unverified until owner-provided auth state and
  telemetry export are available.

Full sanitized benchmark summary follows.

---

# MemoryWell deployed performance report

- Run: `baseline-2026-12-29-public`
- Base origin: `https://thankful-desert-0815f2403.6.azurestaticapps.net`
- Generated: 2026-12-29T06:05:47.073Z
- Deployment revision: unavailable
- Environment: unavailable
- Repetitions: 3; idle wait: 60000 ms
- Browser: 161.0.8219.4

## Availability

| Area                     | Status         | Detail                                      |
| ------------------------ | -------------- | ------------------------------------------- |
| Public landing           | measured       |                                             |
| Authenticated journeys   | not-configured | PERF_AUTH_STORAGE_STATE was not configured. |
| Backend/Cosmos telemetry | unavailable    | not-configured                              |

## Budgets

| Budget                    | Target    | Observed p95 | Samples | Status                                                               |
| ------------------------- | --------- | ------------ | ------- | -------------------------------------------------------------------- |
| initial-visible-content   | < 1500 ms | 5273.6 ms    | 5       | not met.                                                             |
| landing-lcp               | < 2500 ms | 5273.6 ms    | 5       | not met.                                                             |
| warm-api-p95              | < 500 ms  | 4184.0 ms    | 3       | not met. Small sample (n<5); p95 is descriptive and may be unstable. |
| warm-dashboard-data-ready | < 2000 ms | unavailable  | 0       | unavailable. No matching samples were captured.                      |

## Summary by journey and cohort

All metric cells are median / p95 (sample count). Missing values are explicit as unavailable.

| Journey        | Cohort     | Samples   | TTFB ms             | FCP ms                | LCP ms                | CLS             | Shell ms              | Content ms            | Data-ready ms         | Requests      | Bytes               | API p50 / p95  | Cache hit % | Error samples |
| -------------- | ---------- | --------- | ------------------- | --------------------- | --------------------- | --------------- | --------------------- | --------------------- | --------------------- | ------------- | ------------------- | -------------- | ----------- | ------------- |
| public-landing | cold       | 3 (small) | 492.7 / 512.2 (n=3) | 5228.0 / 5296.4 (n=2) | 5228.0 / 5296.4 (n=2) | 0.0 / 0.0 (n=3) | 5504.7 / 5511.0 (n=3) | 5508.5 / 5514.8 (n=3) | 5508.5 / 5514.8 (n=3) | 196.0 / 196.0 | 691020.0 / 691075.8 | 185.5 / 216.5  | 1.0         | 3             |
| public-landing | warm       | 3 (small) | 0.8 / 0.9 (n=3)     | 620.0 / 4598.0 (n=3)  | 620.0 / 4598.0 (n=3)  | 0.0 / 0.0 (n=3) | 894.2 / 4951.0 (n=3)  | 897.9 / 4954.6 (n=3)  | 897.9 / 4954.6 (n=3)  | 196.0 / 196.0 | 47635.0 / 47667.4   | 209.7 / 4184.0 | 92.3        | 3             |
| public-landing | idle-first | 1 (small) | 528.7 / 528.7 (n=1) | 5796.0 / 5796.0 (n=1) | 5796.0 / 5796.0 (n=1) | 0.0 / 0.0 (n=1) | 6044.6 / 6044.6 (n=1) | 6048.3 / 6048.3 (n=1) | 6048.3 / 6048.3 (n=1) | 196.0 / 196.0 | 691101.0 / 691101.0 | 222.1 / 222.1  | 1.0         | 1             |

## Backend and Cosmos telemetry

- Status: unavailable (not-configured)
- Spans: total=0, matched=0, unmatched=0
- Cosmos: calls=0, RU=unavailable, throttled=0, failures=0
- Cold worker verified: unavailable
- Deployment revision match: unavailable

## Limitations

- Compare runs only at the same location, browser version, network conditions, dataset and deployment revision.
- Percentiles from small sample counts are descriptive; p95 is unstable when n<5.
- Idle-first workflow delays are not proof of a cold worker start without matched telemetry cold-start spans.
- The benchmark performs read-only GET navigations only; it does not mutate data, call AI endpoints or apply load.
- Reports contain sanitized paths and aggregate metrics only; request/response bodies, cookies, headers, credentials and auth state are never written.
- Authenticated dashboard and navigation cohorts were not measured; only public landing metrics are available.
- Backend/Cosmos telemetry was unavailable (not-configured); cold-start and RU conclusions are unverified.
- Deployment revision was not supplied; confirm the deployed revision before comparing runs.
