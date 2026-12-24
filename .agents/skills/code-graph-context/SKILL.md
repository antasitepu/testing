---
name: code-graph-context
description: Use automatically for eligible gold-monitoring diagnosis, bugfix, feature, refactor, review, impact, dependency, lineage, provenance, test-discovery, code-flow, or cross-module tasks before broad repository reading.
---

# Code Graph Context

Classify before broad reading. Graph output is local static navigation; code and selected tests decide conclusions and authorized work.

## Workflow

1. **Classify** the task: state its category and reason code, then determine eligibility. Set the classified values locally before any usage command. Bypass only simple Git status, non-code text, trivial exact-file edits without a dependency question, outside-codebase work, or an explicit user skip. An explicit graph request overrides a default bypass.

   ```bash
   CODE_GRAPH_TASK_CATEGORY="<classified category>"
   CODE_GRAPH_REASON_CODE="<classified reason code>"
   CODE_GRAPH_TASK_QUERY="<task query for context only>"
   ```

2. Obtain a local usage ID:

   ```bash
   CODE_GRAPH_USAGE_ID="$(rtk python3 -m scripts.code_graph.cli usage-id --json | rtk python3 -c 'import json,sys; print(json.load(sys.stdin)["usageId"])')"
   ```

   For a bypass, record aggregate metadata only, then stop graph work; never put raw task text in `usage-record`:

   ```bash
   rtk python3 -m scripts.code_graph.cli usage-record --usage-id "$CODE_GRAPH_USAGE_ID" --event-type task_bypassed --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE"
   ```

3. For an eligible task, **retrieve** JSON context with all required usage flags. `--digest-query` is optional and local.

   ```bash
   rtk python3 -m scripts.code_graph.cli context "$CODE_GRAPH_TASK_QUERY" --format json --usage-id "$CODE_GRAPH_USAGE_ID" --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE" --retrieval-stage pre_task --refinement-count 0 --digest-query
   ```

4. Inspect **health** before acting: `graph.sourceCommit`, `graph.currentCommit`, `graph.dirty`, `graph.refreshed`, budget requested/estimated/truncated, warnings, and omitted items. If needed, select one exact path or seed from the first pack and make this sole refinement; do not repeat or broaden it.

   ```bash
   CODE_GRAPH_REFINEMENT_PATH="<exact repository-relative path from first pack>"
   rtk python3 -m scripts.code_graph.cli context "$CODE_GRAPH_TASK_QUERY" --format json --usage-id "$CODE_GRAPH_USAGE_ID" --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE" --retrieval-stage refinement --refinement-count 1 --path "$CODE_GRAPH_REFINEMENT_PATH"
   ```

5. Read the authoritative **source** selected by the pack. Then perform only the diagnosis or authorized **change**; graph use never broadens authority.
6. After an authorized code change, run this separate **post-change** query for each changed entrypoint and use its source/test relationships to select verification. This is not a refinement.

   ```bash
   CODE_GRAPH_CHANGED_ENTRYPOINT="<changed repository-relative entrypoint>"
   rtk python3 -m scripts.code_graph.cli context "$CODE_GRAPH_CHANGED_ENTRYPOINT" --format json --usage-id "$CODE_GRAPH_USAGE_ID" --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE" --retrieval-stage post_change --refinement-count 0 --path "$CODE_GRAPH_CHANGED_ENTRYPOINT"
   ```

7. **Verify** selected and mandatory repository tests, then record verification and completion without task text:

   ```bash
   rtk python3 -m scripts.code_graph.cli usage-record --usage-id "$CODE_GRAPH_USAGE_ID" --event-type task_verified --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE" --verification-outcome passed
   rtk python3 -m scripts.code_graph.cli usage-record --usage-id "$CODE_GRAPH_USAGE_ID" --event-type task_completed --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE"
   ```

8. On retrieval, refresh, or pack error, record `context_fallback` with one public code: `refresh_failed`, `retrieval_failed`, `no_relevant_context`, or `pack_unusable`. Then use direct `rtk rg`, authoritative source, and tests, and never rely on stale output:

   ```bash
   rtk python3 -m scripts.code_graph.cli usage-record --usage-id "$CODE_GRAPH_USAGE_ID" --event-type context_fallback --task-category "$CODE_GRAPH_TASK_CATEGORY" --reason-code "$CODE_GRAPH_REASON_CODE" --fallback-code refresh_failed
   rtk rg "<exact selector>" .
   ```

## Authority

Never let this skill broaden authority to edit, commit, merge, access the network, or write to external systems.
