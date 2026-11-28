import pytest

from paper.stats.analysis import (
    benjamini_hochberg,
    cohens_kappa,
    exact_mcnemar,
    holm_bonferroni,
    wilson_interval,
    zero_failure_sample_size,
)


def test_registered_wilson_values() -> None:
    first = wilson_interval(57, 60)
    second = wilson_interval(190, 200)
    assert (round(first.lower, 3), round(first.upper, 3)) == (0.863, 0.983)
    assert (round(second.lower, 3), round(second.upper, 3)) == (0.91, 0.973)


def test_zero_failure_and_mcnemar_reference_values() -> None:
    assert zero_failure_sample_size(0.01) == 299
    assert exact_mcnemar(10, 2).p_value == 0.03857421875


def test_kappa_hand_table() -> None:
    # 8 agreements and 2 disagreements, balanced marginal prevalence.
    result = cohens_kappa(["a"] * 4 + ["b"] * 4 + ["a", "b"], ["a"] * 4 + ["b"] * 4 + ["b", "a"])
    assert result.estimate == pytest.approx(0.6)


def test_multiplicity_corrections_preserve_input_order() -> None:
    assert holm_bonferroni([0.001, 0.04, 0.2]) == [True, False, False]
    assert benjamini_hochberg([0.04, 0.001, 0.2]) == [False, True, False]
