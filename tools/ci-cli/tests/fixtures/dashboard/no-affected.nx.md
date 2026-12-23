### Nx execution and cache
- **Execution mode:** no-op — No affected Nx projects in scope; local no-op.
- **Nx Cloud:** enabled — Nx Cloud invocation used workspace credentials. · [Nx Cloud run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1)

<details><summary>Nx invocations (1)</summary>

| Invocation | Mode | Scope | Command | Duration | Exit | Tasks | Cache |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `nx-validation` | no-op | affected | `pnpm exec nx affected -t lint build format:check test:coverage --base=base --head=head` | 0.4s | 0 | 0 | 0 remote / 0 local / 0 miss |

</details>

- **Nx task metadata:** available — available invocations 1 · unavailable 0 · incomplete 0
- **Cache hit rate:** unavailable — measured denominator: cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)
- **Tasks:** total 0 · passed 0 · failed 0 · skipped 0 · cancelled 0 · unknown 0
- **Cache breakdown:** remote hits 0 · local hits 0 · misses 0 · non-cacheable 0 · unknown cache 0
