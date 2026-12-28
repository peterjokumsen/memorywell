## 0.1.23 (2026-12-28)

### 🚀 Features

- **provision:** grant deploying principal Cosmos data-plane RBAC in non-prod ([#507](https://github.com/peterjokumsen/memorywell/pull/507), [#511](https://github.com/peterjokumsen/memorywell/pull/511))
- **deploy:** package Python artifacts and switch Flex runtimes ([#501](https://github.com/peterjokumsen/memorywell/pull/501))
- **ci-dashboard:** publish reports without screenshots ([#458](https://github.com/peterjokumsen/memorywell/pull/458))
- **ci-dashboard:** migrate report app and add dashboard loader ([#455](https://github.com/peterjokumsen/memorywell/pull/455))
- **infra:** add staging lifecycle guards and docs ([#449](https://github.com/peterjokumsen/memorywell/pull/449))
- **cli:** add staging publish parity and scoped identity ([#448](https://github.com/peterjokumsen/memorywell/pull/448))
- **infra:** add deployment profiles and networkless dev ([#447](https://github.com/peterjokumsen/memorywell/pull/447))
- **screenshot-report:** theme landing page and split UI ([#416](https://github.com/peterjokumsen/memorywell/pull/416), [#412](https://github.com/peterjokumsen/memorywell/issues/412))
- **cli:** add guarded owner bootstrap and recovery commands ([#389](https://github.com/peterjokumsen/memorywell/pull/389))
- **ci:** gate CI on preflight and update E2E workflows ([#398](https://github.com/peterjokumsen/memorywell/pull/398))
- **cli:** improve provisioning UX and teardown reliability ([#369](https://github.com/peterjokumsen/memorywell/pull/369))
- **ci:** optimize CI scope, inputs and cache reuse ([#379](https://github.com/peterjokumsen/memorywell/pull/379), [#381](https://github.com/peterjokumsen/memorywell/pull/381))
- **nx:** infer Bicep validation targets and executors ([#347](https://github.com/peterjokumsen/memorywell/pull/347), [#375](https://github.com/peterjokumsen/memorywell/pull/375))

### 🩹 Fixes

- **deploy:** increase foundation output retry budget ([#515](https://github.com/peterjokumsen/memorywell/pull/515), [#516](https://github.com/peterjokumsen/memorywell/pull/516))
- **validate:** bounded retry for App Insights connection string ([#492](https://github.com/peterjokumsen/memorywell/pull/492), [#514](https://github.com/peterjokumsen/memorywell/pull/514))
- **provision:** pass resource-group tags as separate args ([#507](https://github.com/peterjokumsen/memorywell/pull/507), [#509](https://github.com/peterjokumsen/memorywell/pull/509))
- **infra:** grant dev operator Cosmos data access ([#460](https://github.com/peterjokumsen/memorywell/pull/460))
- **ci:** streamline summaries and test annotations ([#349](https://github.com/peterjokumsen/memorywell/pull/349), [#373](https://github.com/peterjokumsen/memorywell/pull/373))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.22 (2026-12-23)

### 🚀 Features

- **ci:** add structured CI reports and non-distributed baseline ([#349](https://github.com/peterjokumsen/memorywell/pull/349), [#356](https://github.com/peterjokumsen/memorywell/pull/356))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.21 (2026-12-23)

### 🚀 Features

- **infra:** default new environments to GHCR ([#355](https://github.com/peterjokumsen/memorywell/pull/355))

### 🩹 Fixes

- **infra:** make private DNS zones conditional ([#353](https://github.com/peterjokumsen/memorywell/pull/353))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.20 (2026-12-23)

### 🚀 Features

- **nx-cloud:** set up nx cloud workspace ([#343](https://github.com/peterjokumsen/memorywell/pull/343), [#344](https://github.com/peterjokumsen/memorywell/issues/344))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.19 (2026-12-23)

### 🚀 Features

- **events:** consume storage queues with durable claims ([#345](https://github.com/peterjokumsen/memorywell/pull/345))
- **events:** provision direct storage queue delivery ([#342](https://github.com/peterjokumsen/memorywell/pull/342))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.18 (2026-12-23)

### 🚀 Features

- **web-dashboard:** redesign family chronicle hub ([#334](https://github.com/peterjokumsen/memorywell/pull/334), [#228](https://github.com/peterjokumsen/memorywell/issues/228))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.17 (2026-12-22)

### 🩹 Fixes

- **ci:** select reliable screenshot baseline provenance ([#322](https://github.com/peterjokumsen/memorywell/pull/322))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.16 (2026-12-22)

### 🚀 Features

- **screenshot-report:** add actionable overview and provenance ([#300](https://github.com/peterjokumsen/memorywell/pull/300))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.15 (2026-12-22)

### 🚀 Features

- **infra:** add private networking for data services ([#293](https://github.com/peterjokumsen/memorywell/pull/293))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.14 (2026-12-22)

### 🩹 Fixes

- **provision:** export derived env for shared deployment ([#306](https://github.com/peterjokumsen/memorywell/pull/306), [#305](https://github.com/peterjokumsen/memorywell/issues/305))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.13 (2026-12-22)

### 🩹 Fixes

- **data:** add durability verification, backups and restore runbook ([#265](https://github.com/peterjokumsen/memorywell/pull/265), [#88](https://github.com/peterjokumsen/memorywell/issues/88))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.12 (2026-12-22)

### 🚀 Features

- **finops:** measure Azure spend and enforce cost guardrails ([#260](https://github.com/peterjokumsen/memorywell/pull/260), [#239](https://github.com/peterjokumsen/memorywell/issues/239))
- **observability:** add end-to-end OpenTelemetry, workbook, and telemetry verification ([#271](https://github.com/peterjokumsen/memorywell/pull/271), [#100](https://github.com/peterjokumsen/memorywell/issues/100))

### 🩹 Fixes

- **infra:** protect persistent archive from development teardown ([#259](https://github.com/peterjokumsen/memorywell/pull/259), [#240](https://github.com/peterjokumsen/memorywell/issues/240))
- **quality:** resolve post-merge Sonar findings ([#273](https://github.com/peterjokumsen/memorywell/pull/273))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.11 (2026-12-21)

### 🚀 Features

- **infra:** migrate container image build/publish from ACR to GHCR ([#266](https://github.com/peterjokumsen/memorywell/pull/266), [#128](https://github.com/peterjokumsen/memorywell/issues/128))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.10 (2026-12-21)

### 🚀 Features

- **infra:** compare Cosmos serverless and provisioned free-tier hosting ([#262](https://github.com/peterjokumsen/memorywell/pull/262), [#242](https://github.com/peterjokumsen/memorywell/issues/242))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.9 (2026-12-21)

### 🚀 Features

- **functions:** complete Service Bus consumer triggers, subscriptions, and receiver RBAC ([#211](https://github.com/peterjokumsen/memorywell/pull/211), [#105](https://github.com/peterjokumsen/memorywell/issues/105))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.8 (2026-12-21)

### 🚀 Features

- **events:** publish domain events and provision Event Grid publisher access ([#208](https://github.com/peterjokumsen/memorywell/pull/208), [#104](https://github.com/peterjokumsen/memorywell/issues/104))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.7 (2026-12-21)

### 🚀 Features

- **web:** add screenshot report gallery and Pages publishing ([#219](https://github.com/peterjokumsen/memorywell/pull/219), [#216](https://github.com/peterjokumsen/memorywell/issues/216))
- **functions:** implement real Event Grid handlers and authenticated subscriptions ([#210](https://github.com/peterjokumsen/memorywell/pull/210), [#102](https://github.com/peterjokumsen/memorywell/issues/102))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.6 (2026-12-21)

### 🚀 Features

- **backend:** implement persistent memory processing, embeddings/RAG, and Guardian workflows ([#209](https://github.com/peterjokumsen/memorywell/pull/209), [#107](https://github.com/peterjokumsen/memorywell/issues/107))
- **web:** capture and compare Playwright screenshots ([#213](https://github.com/peterjokumsen/memorywell/pull/213), [#205](https://github.com/peterjokumsen/memorywell/issues/205), [#206](https://github.com/peterjokumsen/memorywell/issues/206))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.5 (2026-12-21)

### 🚀 Features

- **security:** enforce authentication, authorization, and explicit CORS ([#207](https://github.com/peterjokumsen/memorywell/pull/207), [#106](https://github.com/peterjokumsen/memorywell/issues/106))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.4 (2026-12-21)

### 🩹 Fixes

- **quality:** resolve open SonarCloud findings ([#197](https://github.com/peterjokumsen/memorywell/pull/197), [#182](https://github.com/peterjokumsen/memorywell/issues/182))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.3 (2026-12-21)

### 🩹 Fixes

- **web:** normalise contributor displayAlias to one shape ([#198](https://github.com/peterjokumsen/memorywell/pull/198), [#150](https://github.com/peterjokumsen/memorywell/issues/150))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.2 (2026-12-21)

### 🚀 Features

- **release:** list updated projects in PR body ([#193](https://github.com/peterjokumsen/memorywell/pull/193), [#192](https://github.com/peterjokumsen/memorywell/issues/192))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.1 (2026-12-21)

### 🩹 Fixes

- **release:** repair post-merge publishing and branch cleanup ([#190](https://github.com/peterjokumsen/memorywell/pull/190), [#189](https://github.com/peterjokumsen/memorywell/issues/189))

### ❤️ Thank You

- Peter Jokumsen

## 0.1.0 (2026-12-21)

### 🚀 Features

- **release:** PR-based release workflow with auto-merge ([#177](https://github.com/peterjokumsen/memorywell/pull/177), [#116](https://github.com/peterjokumsen/memorywell/issues/116))
- **release:** automate versioning and releases with Nx Release ([#116](https://github.com/peterjokumsen/memorywell/pull/116), [#121](https://github.com/peterjokumsen/memorywell/pull/121))
- **cli:** replace Python automation scripts with the Go CLI ([#159](https://github.com/peterjokumsen/memorywell/pull/159), [#163](https://github.com/peterjokumsen/memorywell/pull/163))

### 🩹 Fixes

- **release:** publish tags after squash merge ([#187](https://github.com/peterjokumsen/memorywell/pull/187), [#116](https://github.com/peterjokumsen/memorywell/issues/116))
- **web:** load es-module-shims polyfill so deployed web-shell boots ([#166](https://github.com/peterjokumsen/memorywell/pull/166))

### ❤️ Thank You

- Peter Jokumsen
