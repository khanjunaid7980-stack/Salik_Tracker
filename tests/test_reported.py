import pytest

from salik.reported import (
    check_identities, load_reported, parse_quarter, prior_year, quarter_of,
    quarter_rows, shift_quarter,
)


@pytest.fixture(scope="module")
def checks():
    return check_identities(load_reported())


def row(checks, period, kind):
    r = checks[(checks.period == period) & (checks.check == kind)]
    assert len(r) == 1
    return r.iloc[0]


def test_toll_identity_9m_and_q3_2026(checks):
    r = row(checks, "9M-2026", "toll")
    assert r.passed and r.expected == pytest.approx(1810.2) and abs(r.gap_pct) < 0.03
    r = row(checks, "Q3-2026", "toll")
    assert r.passed and r.expected == pytest.approx(607.0) and abs(r.gap_pct) < 0.06


def test_chargeable_split_9m_within_tolerance(checks):
    r = row(checks, "9M-2026", "split")
    assert r.passed and r.gap == pytest.approx(0.1)  # 44.5 kept as reported
    assert row(checks, "Q3-2026", "split").passed
    assert row(checks, "FY-2025", "split").passed


def test_all_applicable_checks_pass(checks):
    assert checks.passed.all()


def test_notes_with_commas_survive_csv_quoting():
    df = load_reported()
    q1 = df[df.period == "Q1-2025"].iloc[0]
    assert "counted as off-peak" in q1.note and "," in q1.note
    assert df.shape[1] == 13
    q3 = df[df.period == "Q3-2026"].iloc[0]
    assert q3.total_rev == 705.3 and (q3.peak_trips, q3.offpeak_trips, q3.zero_trips) == (52.3, 73.3, 15.2)
    assert set(df.basis) == {"release"} and not df.derived.any()


def test_quarter_helpers():
    assert parse_quarter("Q3-2026") == (2026, 3)
    assert shift_quarter("Q1-2026", -1) == "Q4-2025"
    assert shift_quarter("Q4-2026", 1) == "Q1-2027"
    assert prior_year("Q4-2026") == "Q4-2025"
    import datetime as dt
    assert quarter_of(dt.date(2026, 12, 8)) == "Q4-2026"
    with pytest.raises(ValueError):
        parse_quarter("FY-2025")


def test_quarter_rows_excludes_aggregates():
    q = quarter_rows(load_reported())
    assert list(q.period) == ["Q1-2025", "Q2-2025", "Q3-2025", "Q4-2025", "Q1-2026", "Q2-2026", "Q3-2026"]
