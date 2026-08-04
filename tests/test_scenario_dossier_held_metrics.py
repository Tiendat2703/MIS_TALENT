"""The dossier has to say what stayed put, not only what moved.

PUB-006 asks the run to explain why a decision changed **or stayed the same**.
Reporting only differences is right until nothing differs: the analyst is then
handed an empty dossier and writes that the run could not quantify anything,
when it quantified everything and none of it shifted.
"""

from __future__ import annotations

from app.service.scenario_dossier import build_change_dossier


def _comparison(before_details: dict, after_details: dict, **extra) -> dict:
    def side(details: dict) -> dict:
        return {
            "finance_pack": {
                "packs": [{"contract_id": "CON-004", "finance_details": details}]
            }
        }

    return {
        "scenario_id": "S-1",
        "baseline_session_id": 1,
        "before": side(before_details),
        "after": side(after_details),
        **extra,
    }


def test_a_metric_that_did_not_move_is_reported_with_its_standing_value():
    dossier = build_change_dossier(
        _comparison(
            {"funding_need": 710_000_000, "gross_margin": 0.24},
            {"funding_need": 710_000_000, "gross_margin": 0.24},
        ),
        contract_id="CON-004",
    )

    assert dossier.metric_deltas == []
    held = {item.label: item.value for item in dossier.metrics_held}
    assert held["Nhu cầu vốn danh mục"] == 710_000_000
    assert held["Biên lợi nhuận đã ký"] == 0.24
    units = {item.label: item.unit for item in dossier.metrics_held}
    assert units["Nhu cầu vốn danh mục"] == "currency"
    assert units["Biên lợi nhuận đã ký"] == "rate"


def test_a_metric_that_moved_is_never_also_reported_as_held():
    dossier = build_change_dossier(
        _comparison(
            {"funding_need": 710_000_000, "gross_margin": 0.24},
            {"funding_need": 887_400_000, "gross_margin": 0.24},
        ),
        contract_id="CON-004",
    )

    assert [item.key for item in dossier.metric_deltas] == ["funding_need"]
    assert "funding_need" not in {item.key for item in dossier.metrics_held}
    assert "gross_margin" in {item.key for item in dossier.metrics_held}


def test_only_figures_the_dossier_can_name_are_reported_as_held():
    """Every pack carries internal plumbing that means nothing to a reader.

    Held metrics reuse the same label table the deltas do, so a pack gaining an
    internal counter cannot pad the panel with it.
    """
    dossier = build_change_dossier(
        _comparison(
            {"funding_need": 710_000_000, "some_internal_counter": 12},
            {"funding_need": 710_000_000, "some_internal_counter": 12},
        ),
        contract_id="CON-004",
    )

    assert [item.key for item in dossier.metrics_held] == ["funding_need"]


def test_a_figure_missing_from_one_side_is_not_called_unchanged():
    dossier = build_change_dossier(
        _comparison({"funding_need": 710_000_000}, {}),
        contract_id="CON-004",
    )

    assert dossier.metrics_held == []


def test_a_pack_stored_in_an_unexpected_shape_degrades_instead_of_raising():
    """The panel explains a run; a malformed pack costs the explanation only.

    Each of these once raised out of the endpoint, which turned a display
    problem into a failed request.
    """
    for comparison in (
        {},
        {"before": {"finance_pack": ["x"]}, "after": {"finance_pack": "y"}},
        {
            "before": {"finance_pack": {"packs": ["x"], "portfolio_analysis": []}},
            "after": {"finance_pack": {"packs": ["y"], "portfolio_analysis": "z"}},
        },
        {"before": {"decision_pack": 5}, "after": {"decision_pack": []}},
        {"before": {"risk_pack": 9}, "after": {"risk_pack": "z"}},
        {"changes": "not-a-list"},
    ):
        dossier = build_change_dossier(comparison, contract_id="CON-004")
        assert dossier.metric_deltas == []
        assert dossier.metrics_held == []
