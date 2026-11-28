from paper.e4x.checker import run


def test_quick_e4x_is_exhaustive_and_agrees() -> None:
    result = run(False)
    assert result["logs"] == 9
    assert result["behaviours_checked"] == 52
    assert result["violations"] == []
    assert result["engine_verify_disagreements"] == []
    assert len(result["revision_1"]["counterexamples"]) == 2
