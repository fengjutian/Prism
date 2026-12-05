from evals.memory_review import Case, evaluate


def test_reports_missed_conflicts_and_flagged_nonconflicts_without_sample_text():
    report = evaluate(
        [
            Case(id="miss", profile="Use metric units", memory="Distance expressed in miles", conflict=True),
            Case(
                id="noise",
                profile="Editor theme light",
                memory="Editor theme chosen for another project",
                conflict=False,
            ),
        ]
    )
    assert report["false_negative"] == report["false_positive"] == 1
    assert report["recall"] == report["precision"] == 0
    assert {error["id"] for error in report["errors"]} == {"miss", "noise"}
