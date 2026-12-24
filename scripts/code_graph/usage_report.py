"""Deterministic, aggregate-only Code Graph pilot usage reporting."""

from collections.abc import Mapping, Sequence
from typing import Any, Dict

from .usage import SELECTED_COUNT_KEYS


_BYPASS_CATEGORIES = frozenset({
    "trivial_git",
    "trivial_text",
    "trivial_exact_file",
    "outside_codebase",
})
_RETRIEVAL_EVENT_TYPES = frozenset({"context_retrieved", "context_refined"})
_ADOPTION_THRESHOLD = 0.90
_RECALL_THRESHOLD = 0.90
_LIMITATIONS = [
    "Actual model token usage is not observable.",
    "Observed adoption excludes tasks that produced no local event.",
    "Retrieval duration does not prove causal task-time savings.",
]


def build_usage_report(
    events: Sequence[Mapping[str, Any]],
    benchmark_aggregate: Mapping[str, Any],
    minimum_eligible: int = 20,
) -> Dict[str, Any]:
    """Summarize validated local events without retaining event identifiers."""
    _validate_minimum_eligible(minimum_eligible)
    task_state = _task_state(events)
    retrieval = _retrieval_metrics(events)
    eligible_completed = sum(
        state["eligible_completion_index"] is not None
        for state in task_state.values()
    )
    retrieval_before_completion = sum(
        state["eligible_completion_index"] is not None
        and state["retrieval_before_completion"]
        for state in task_state.values()
    )
    bypassed = sum(state["bypassed"] for state in task_state.values())
    observed_rate = _ratio(retrieval_before_completion, eligible_completed)
    outcomes = _verification_outcomes(events)
    mandatory_recall = benchmark_aggregate["mandatoryRecall"]
    minimum_eligible_met = eligible_completed >= minimum_eligible
    adoption_met = observed_rate >= _ADOPTION_THRESHOLD
    recall_met = mandatory_recall >= _RECALL_THRESHOLD
    ready_for_decision = (
        minimum_eligible_met
        and adoption_met
        and recall_met
        and retrieval["maximumRefinementCount"] <= 1
    )
    return {
        "schemaVersion": 1,
        "tasks": {
            "eligibleCompleted": eligible_completed,
            "bypassed": bypassed,
            "retrievalBeforeCompletion": retrieval_before_completion,
        },
        "adoption": {"observedRate": observed_rate},
        "retrieval": retrieval,
        "verification": {"outcomes": outcomes},
        "benchmark": {
            "mandatoryRecall": mandatory_recall,
            "estimatedContextTokens": benchmark_aggregate["estimatedContextTokens"],
            "manualWorkflowBaselineTokens": (
                benchmark_aggregate["manualWorkflowBaselineTokens"]
            ),
            "manualWorkflowSaving": benchmark_aggregate["manualWorkflowSaving"],
        },
        "pilot": {
            "minimumEligible": minimum_eligible,
            "minimumEligibleMet": minimum_eligible_met,
            "adoptionThreshold": _ADOPTION_THRESHOLD,
            "adoptionMet": adoption_met,
            "recallThreshold": _RECALL_THRESHOLD,
            "recallMet": recall_met,
            "readyForDecision": ready_for_decision,
        },
        "limitations": list(_LIMITATIONS),
    }


def _validate_minimum_eligible(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10000:
        raise ValueError("minimum_eligible must be an integer from 1 through 10000")


def _task_state(events: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    state_by_usage_id: Dict[str, Dict[str, Any]] = {}
    for index, event in enumerate(events):
        usage_id = event["usageId"]
        state = state_by_usage_id.setdefault(
            usage_id,
            {
                "eligible_completion_index": None,
                "first_completion_index": None,
                "retrieval_indices": [],
                "bypassed": False,
            },
        )
        event_type = event["eventType"]
        if _is_complete_pre_task_retrieval(event):
            state["retrieval_indices"].append(index)
        if event_type == "task_bypassed":
            state["bypassed"] = True
        if event_type != "task_completed":
            continue
        if state["first_completion_index"] is None:
            state["first_completion_index"] = index
        if (
            event["taskCategory"] not in _BYPASS_CATEGORIES
            and state["eligible_completion_index"] is None
        ):
            state["eligible_completion_index"] = index

    for state in state_by_usage_id.values():
        completion_index = state["first_completion_index"]
        state["retrieval_before_completion"] = (
            state["eligible_completion_index"] is not None
            and completion_index is not None
            and any(index < completion_index for index in state["retrieval_indices"])
        )
    return state_by_usage_id


def _retrieval_metrics(events: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    selected_counts = {key: 0 for key in SELECTED_COUNT_KEYS}
    retrieved_count = 0
    refined_count = 0
    fallback_count = 0
    requested_tokens = 0
    estimated_tokens = 0
    duration_ms_total = 0
    truncated_count = 0
    maximum_refinement_count = 0
    for event in events:
        event_type = event["eventType"]
        if event_type == "context_fallback":
            fallback_count += 1
            continue
        if event_type not in _RETRIEVAL_EVENT_TYPES:
            continue
        if event_type == "context_retrieved":
            retrieved_count += 1
        else:
            refined_count += 1
        context = event.get("context", {})
        requested_tokens += context.get("requestedTokens", 0)
        estimated_tokens += context.get("estimatedTokens", 0)
        for key in SELECTED_COUNT_KEYS:
            selected_counts[key] += context.get("selectedCounts", {}).get(key, 0)
        duration_ms_total += context.get("retrievalDurationMs", 0)
        truncated_count += int(context.get("truncated", False))
        maximum_refinement_count = max(
            maximum_refinement_count, context.get("refinementCount", 0)
        )
    retrieval_count = retrieved_count + refined_count
    attempt_count = retrieval_count + fallback_count
    return {
        "retrievedCount": retrieved_count,
        "refinedCount": refined_count,
        "fallbackCount": fallback_count,
        "fallbackRate": _ratio(fallback_count, attempt_count),
        "requestedTokens": requested_tokens,
        "estimatedTokens": estimated_tokens,
        "selectedCounts": selected_counts,
        "durationMsTotal": duration_ms_total,
        "durationMsAverage": _ratio(duration_ms_total, retrieval_count),
        "truncatedCount": truncated_count,
        "maximumRefinementCount": maximum_refinement_count,
    }


def _verification_outcomes(events: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    outcomes: Dict[str, int] = {}
    for event in events:
        if event["eventType"] != "task_verified":
            continue
        outcome = event.get("verificationOutcome")
        if outcome is not None:
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return {outcome: outcomes[outcome] for outcome in sorted(outcomes)}


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _is_complete_pre_task_retrieval(event: Mapping[str, Any]) -> bool:
    if (
        event.get("eventType") != "context_retrieved"
        or event.get("retrievalStage") != "pre_task"
    ):
        return False
    graph = event.get("graph")
    context = event.get("context")
    if not isinstance(graph, Mapping) or not isinstance(context, Mapping):
        return False
    required_graph_fields = {
        "sourceCommit",
        "currentCommit",
        "contentHash",
        "dirty",
        "refreshed",
    }
    required_context_fields = {
        "requestedTokens",
        "estimatedTokens",
        "selectedCounts",
        "truncated",
        "refinementCount",
        "retrievalDurationMs",
    }
    selected_counts = context.get("selectedCounts")
    return (
        required_graph_fields.issubset(graph)
        and required_context_fields.issubset(context)
        and isinstance(selected_counts, Mapping)
        and set(SELECTED_COUNT_KEYS).issubset(selected_counts)
        and context.get("refinementCount") == 0
    )
