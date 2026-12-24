@RTK.md

## ADAPTIVE CODE GRAPH POLICY

Before broad repository reading, classify each task. Use
`$code-graph-context` for diagnosis, bugfix, feature, refactor, review,
impact, dependency, lineage, provenance, test discovery, code-flow, and
cross-module work. An explicit user request to use the graph overrides a
default bypass.

Bypass is allowed only for simple Git status, non-code text, trivial exact-file
edits with no dependency question, outside-codebase tasks, or an explicit user
skip. Record a bypass as `task_bypassed`.

For graph work, inspect retrieval health and allow maksimal satu pre-task refinement.
Read authoritative source before conclusions or edits. For
authorized code changes, run a separate post-change impact/test query, then
verify and record completion events.

If retrieval, refresh, or the pack is unusable, use direct `rtk rg` and source
fallback; never rely on stale packs. Graph use never broadens authority to
edit, commit, merge, access the network, or write to external systems.

## APP RUN STORAGE RULE

Always launch the app with `make app` / `make start` / `scripts/run-app.sh`.
Do not call `make app APP_CLEAN=1`, `scripts/run-app.sh --clean`, `make web-build`,
or `rm -rf web/dist` unless the user explicitly asks for a clean rebuild.
App runs must reuse fresh builds: `web/dist` is rebuilt only when sources are
newer, Cargo reuses unchanged artifacts, and app runs set `CARGO_INCREMENTAL=0`
to avoid unbounded target growth. Do not purge `target/` or `web/node_modules`
for routine runs.
