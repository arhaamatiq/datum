"""Datum Build 1 benchmark corpus, Breakwater validator audit adapter, and statistical runner."""

from __future__ import annotations

from typing import Any

from datum_eval.breakwater_adapter import (
    BENCHMARK,
    CadValidatorBenchmark,
    MutationCaseResult,
    ValidatorAuditReport,
    WeakenedMutantResult,
    run_validator_mutation_audit,
)
from datum_eval.corpus import (
    DEFAULT_CORPUS_PATH,
    FrozenCorpus,
    generate_frozen_corpus,
    load_corpus,
)

_RUNNER_EXPORTS = {
    "Build1EvalSummary",
    "ModeSummary",
    "PairedComparison",
    "mcnemar_exact_p",
    "render_markdown_report",
    "run_build1_evaluation",
    "select_stratified_held_out_tasks",
}


def __getattr__(name: str) -> Any:
    if name in _RUNNER_EXPORTS:
        from datum_eval import runner

        return getattr(runner, name)
    raise AttributeError(f"module 'datum_eval' has no attribute {name!r}")


__all__ = [
    "BENCHMARK",
    "DEFAULT_CORPUS_PATH",
    "Build1EvalSummary",
    "CadValidatorBenchmark",
    "FrozenCorpus",
    "ModeSummary",
    "MutationCaseResult",
    "PairedComparison",
    "ValidatorAuditReport",
    "WeakenedMutantResult",
    "generate_frozen_corpus",
    "load_corpus",
    "mcnemar_exact_p",
    "render_markdown_report",
    "run_build1_evaluation",
    "run_validator_mutation_audit",
    "select_stratified_held_out_tasks",
]
