# Lighthouse mobile validation — 2026-12-29

Work item: #522. This report records the local production-build Lighthouse
baseline/after comparison for the stacked performance changes and the
authenticated Playwright re-validation against the existing dev deployment.
No deployment, GitHub merge, infrastructure, region, Flex size or always-ready
configuration change was made for this run.

## Tool and browser conditions

| Field                  | Value                                                                                   |
| ---------------------- | --------------------------------------------------------------------------------------- |
| Lighthouse CLI         | `lighthouse@13.6.0` (`npx --yes lighthouse@13.6.0`)                                     |
| Browser                | Chrome 159.0.8154.112 (`/usr/bin/google-chrome`), Lighthouse UA `HeadlessChrome/159`    |
| Form factor            | Mobile, 412×823, DPR 1.75                                                               |
| Network/CPU throttling | Lighthouse simulated mobile: 150 ms RTT, 1,638.4 Kbps, 4× CPU slowdown                  |
| Origin / serving       | `http://127.0.0.1:4173/browser` production shell build, gzip, SPA fallback, 401 session |
| Cache                  | Fresh Lighthouse profile per run; index/robots `no-cache`; hashed assets immutable      |
| Baseline revision      | `b173739` (`origin/main` with #555–#558 merged)                                         |
| After revision         | `c75df07` (self-hosted Fontsource Roboto + JS/layout/metadata layers)                   |
| Repetitions            | Three sequential runs per revision, same server and Chrome build                        |

To reproduce against a local production shell build:

```sh
pnpm exec nx build web-shell --skip-nx-cache
# Serve dist/apps/web-shell/browser on http://127.0.0.1:4173 with SPA fallback,
# gzip, 401 JSON for /api/session, fresh index/robots and immutable hashed assets,
# matching the SWA static deployment behavior.
CHROME_PATH=/usr/bin/google-chrome npx --yes lighthouse@13.6.0 http://127.0.0.1:4173/ \
  --quiet --output=json --output-path=/tmp/mw-lighthouse-after.json \
  --only-categories=performance,accessibility,best-practices,seo \
  --chrome-flags='--headless=new --no-sandbox --disable-dev-shm-usage' \
  --form-factor=mobile
```

The local server answered `/api/session` with HTTP 401, matching the expected
signed-out dev behavior; the resulting expected console error and the missing
favicon 404 (owned by #544) keep Best Practices at 96.

## Local production-build results

All timings are milliseconds. Requests are shown as total Lighthouse network
entries / non-blob unique entries; transfer bytes are Lighthouse
`total-byte-weight` (KiB). JS transfer and decoded totals are distinct local JS
URLs (KiB).

| Run               |   Perf |    A11y | BP     | SEO     |       FCP |       LCP |        SI |     TBT |        CLS |     Requests | Transfer KiB | JS files | JS transfer KiB | JS decoded KiB | Unused JS estimate   | Render-blocking |
| ----------------- | -----: | ------: | ------ | ------- | --------: | --------: | --------: | ------: | ---------: | -----------: | -----------: | -------: | --------------: | -------------: | -------------------- | --------------- |
| Before 1          |     94 |     100 | 96     | 82      |     1,890 |     1,890 |     3,717 |     188 |     0.0000 |     189 / 99 |        490.4 |       91 |           439.2 |        1,390.8 | Est. savings 538 KiB | 1,280 ms        |
| Before 2          |     93 |     100 | 96     | 82      |     2,143 |     2,143 |     3,441 |     190 |     0.0000 |     189 / 99 |        490.4 |       91 |           439.2 |        1,390.8 | Est. savings 538 KiB | 450 ms          |
| Before 3          |     93 |     100 | 96     | 82      |     2,146 |     2,146 |     3,461 |     196 |     0.0000 |     189 / 99 |        490.4 |       91 |           439.2 |        1,390.8 | Est. savings 538 KiB | 450 ms          |
| **Before median** | **93** | **100** | **96** | **82**  | **2,143** | **2,143** | **3,461** | **190** | **0.0000** | **189 / 99** |    **490.4** |   **91** |       **439.2** |    **1,390.8** | **538 KiB**          | **450 ms**      |
| After 1           |     96 |     100 | 96     | 100     |     2,000 |     2,000 |     2,000 |     150 |     0.0011 |      61 / 35 |        347.3 |       27 |           288.0 |          852.6 | Est. savings 376 KiB | none            |
| After 2           |     96 |     100 | 96     | 100     |     1,997 |     1,997 |     1,997 |     144 |     0.0011 |      61 / 35 |        347.3 |       27 |           288.0 |          852.6 | Est. savings 376 KiB | none            |
| After 3           |     96 |     100 | 96     | 100     |     2,001 |     2,001 |     2,001 |     138 |     0.0011 |      61 / 35 |        347.3 |       27 |           288.0 |          852.6 | Est. savings 376 KiB | none            |
| **After median**  | **96** | **100** | **96** | **100** | **2,000** | **2,000** | **2,000** | **144** | **0.0011** |  **61 / 35** |    **347.3** |   **27** |       **288.0** |      **852.6** | **376 KiB**          | **none**        |

All three after runs scored **96** (median 96, ≥95 target met). The three runs
are tightly clustered (FCP/LCP/SI 1,997–2,001 ms, TBT 138–150 ms); the
self-hosted font adds one request and ~46.5 KiB transfer but preserves the
render-blocking and JS-download improvements. It adds no external requests and
does not increase CLS beyond the prior 0.0011 residual.

### Deltas and attribution

- **Fonts/render path:** removed the Google Fonts stylesheet/preconnects and
  self-hosted Roboto Variable through `@fontsource-variable/roboto/wght.css`
  in the shared global theme, applied to Material, shell and remotes. The
  static `@fontsource/roboto` alternative required 23,568 + 23,788 + 23,924 =
  71,280 bytes of Latin WOFF2 for weights 400/500/700; the selected variable
  Latin WOFF2 is 46,612 bytes (46,816 bytes transfer), 34.6% smaller while
  covering weights 100–900 including the theme's 600 weight. Only `wght`
  normal is imported and only the Latin subset is requested at runtime
  (`roboto-latin-wght-normal-4TMBEHCA.woff2`); it is content-hashed, served
  `immutable`, and the OFL-1.1 licence is published at `/roboto-OFL-1.1.txt`.
  Render-blocking opportunities (previously a 450–1,280 ms estimate) are gone
  and there are **zero external font requests**. Compared with the original
  Google Fonts baseline (37,552 B WOFF2 + 1,818 B CSS), the self-hosted asset
  is 46,816 B total with no separate blocking CSS request.
  - FCP/LCP median: 2,143 → 2,000 ms; TBT median: 190 → 144 ms; CLS: 0.0000 /
    deployed 0.0898 → 0.0011.
- **Initial JS / federation:** deferred `SessionGate` and the Material chronicle
  menu behind `@defer`, lazy-loaded the locked/unavailable shell routes, removed
  Material/UI-barrel imports from the public landing path and replaced shell
  Material buttons with native styled buttons; both deferred regions include
  `@error` reload recovery fallbacks. Non-blob requests fell 99 → 35 (total
  entries 189 → 61), JS files 91 → 27, JS transfer 439.2 → 288.0 KiB (−34.4%),
  JS decoded 1,390.8 → 852.6 KiB (−38.7%), and total transfer 490.4 → 347.3
  KiB (−29.2%). In the supplied deployed report the unused-JS estimate was
  538 KiB; the local baseline matches at 538 KiB and drops to 376 KiB.
- **Layout/metadata:** reserved hero action/note slots and the SVG intrinsic
  440×340 ratio; CLS moved from the 0.0898 observed in deployed Lighthouse to
  0.0011 locally (the tiny residual is the theme control shifting when sign-in
  appears). Added the meta description, served a valid root-only `robots.txt`
  for non-dev builds, and generated dev-only no-index metadata/header/robots in
  an isolated publish staging copy (so dev configuration cannot leak into
  production builds), so SEO went 82 → 100.
- **Remaining unused JS (376 KiB estimate):** concentrated in Angular core
  (~281 KiB decoded), router (~106 KiB), Native Federation runtime (~101 KiB),
  Angular common/HTTP (~66/39 KiB) and the bootstrap chunk. These are required
  for the current Angular + Native Federation startup architecture; reducing
  them further would require a broader framework/federation migration, which is
  out of scope for this remediation. Angular Material, forms, CDK and the
  workspace UI barrel are no longer requested on public landing.
- Accessibility stayed at 100 and Best Practices at 96 (the expected signed-out
  401 plus favicon 404 owned by #544), with no payment, hosting, region, Flex or
  always-ready changes.

## Deployed dev and authenticated Playwright validation

The existing dev deployment (`https://delightful-ground-01594d003.6.azurestaticapps.net`)
was not redeployed with this stack; no deployment approval was requested or
used. The owner-supplied deployed Lighthouse mobile report was performance 89
(FCP/LCP 1.9 s, SI 5.1 s, TBT 210 ms, CLS 0.09, 538 KiB unused JS, render-blocking
Google Fonts); the after changes are verified on the comparable local production
harness above, not yet on deployed dev.

Authenticated Playwright re-validation used the existing out-of-repo synthetic
owner storage state (never committed) against the current dev URL:

- **Benchmark:** `auth-after-2026-12-29` (`web-perf`), Chromium 161.0.8219.4,
  1280×800, 3 repetitions, 60 s idle wait, 20 samples. All samples completed
  with no missing values or error categories; the intermittent lost-response
  sample from earlier runs did not reproduce.
  - Public landing cold FCP/LCP median 3,620 / p95 3,746 ms; warm median
    868 / p95 936 ms; idle-first 3,224 ms; 188–189 requests and ~501.5 KiB cold
    (~43 KiB warm).
  - Authenticated dashboard cold data-ready median 7,487.9 / p95 9,305.4 ms;
    warm median 1,633.9 / p95 2,776.3 ms.
  - Authenticated navigation warm data-ready median 1,007.7 / p95 1,054.7 ms.
  - Budgets (dashboard loads and SPA navigation measured independently):
    `warm-api-p95` 424.4 ms met (<500 ms); `warm-navigation-data-ready`
    1,054.7 ms p95 (n=3) met (<2000 ms); public initial-visible/LCP and
    `warm-dashboard-data-ready` 2,776.3 ms p95 (n=3, previously masked by the
    combined n=6 budget of 2,585.9 ms) remain unmet on the old deployed
    revision. Telemetry/Cosmos RU and cold-worker provenance remain unavailable
    (not-configured).
- **Startup checks:** anonymous landing renders while `/api/session` is held,
  one session request, anonymous and authenticated protected routes remain
  fail-closed with no landing/dashboard flash, and authenticated deep links
  load after session — all passed (`startup_failures: []`).
- **Read-only owner UI:** dashboard loads only `web-dashboard` with one
  deduplicated `/api/flags` request and review badge `2`; review queue shows two
  cards; timeline SPA navigation loads the seeded memory; no page errors
  (favicon 404 only). Mutation-based review invalidation was verified in the
  prior dev run and was not repeated to keep this run read-only.
- **Live cache/metadata gap:** the currently deployed revision still returns
  `robots.txt` as `text/html`, `/api/session` without `Cache-Control`, and a
  404 favicon. The repo stack includes the landing-only production `robots.txt`
  policy, dev publish overrides (`Disallow: /`, `X-Robots-Tag: noindex, nofollow`
  and meta robots in an isolated staging copy), BFF `no-store` response contract
  (#557), and favicon ownership remains in #544; re-verifying these live
  requires owner-approved deployment.

## Outstanding acceptance items

- Owner review/merge of the stacked PRs and owner-approved dev deployment.
- Re-run deployed-dev Lighthouse (3 mobile runs) and authenticated Playwright
  cache/security checks after deployment to confirm `/api/*` no-store,
  `robots.txt` content type/policy, favicon from #544 and live Cosmos/telemetry
  evidence.
- Actual cost/billing data remains unavailable from the cost CLI; no spend or
  savings are claimed.
