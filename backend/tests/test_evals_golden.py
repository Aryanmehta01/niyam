import json

import pytest

from niyam.evals.corpus import CorpusChunk, passage_in_document, reconstruct_text
from niyam.evals.fixtures import SAMPLE_GOLDEN, sample_corpus, write_sample_golden
from niyam.evals.golden import GoldenLoadError, load_golden
from niyam.evals.lint import LintConfig, lint


def _write(tmp_path, rows, name="golden_vtest.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_sample_golden_loads(tmp_path):
    gs = load_golden(write_sample_golden(tmp_path / "golden_vsample.jsonl"))
    assert gs.version == "vsample" and gs.n == len(SAMPLE_GOLDEN)
    assert gs.by_type()["unanswerable"] == 2


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda q: q.update(type="unanswerable"), "empty gold"),
        (lambda q: q.update(gold=[]), "at least one gold"),
        (lambda q: q.update(type="multi_passage"), "two gold"),
        (lambda q: q.update(reference_answer=""), "reference_answer"),
        (lambda q: q.update(id="Q 1"), "id must be"),
        (lambda q: q.update(extra_field=1), "Extra inputs"),
        (lambda q: q["gold"][0].update(passage="abbreviation nonsense paragraph"), "at least 5 words"),
    ],
)
def test_schema_rejections(tmp_path, mutate, msg):
    q = json.loads(json.dumps(SAMPLE_GOLDEN[0]))
    mutate(q)
    with pytest.raises(GoldenLoadError) as e:
        load_golden(_write(tmp_path, [q]))
    assert msg in str(e.value)


def test_duplicate_ids_and_bad_json_collected(tmp_path):
    p = tmp_path / "golden_vx.jsonl"
    p.write_text(json.dumps(SAMPLE_GOLDEN[0]) + "\n{not json\n" + json.dumps(SAMPLE_GOLDEN[0]) + "\n")
    with pytest.raises(GoldenLoadError) as e:
        load_golden(p)
    assert any("invalid JSON" in m for m in e.value.errors)
    assert any("duplicate id: s001" in m for m in e.value.errors)


def test_lint_sample_set_against_sample_corpus(tmp_path):
    p = write_sample_golden(tmp_path / "golden_vsample.jsonl")
    rep = lint(p, sample_corpus(), LintConfig(draft=True))
    assert rep.ok, rep.render()
    # s003's passage straddles two chunks: allowed, but flagged
    assert any("s003" in w and "straddles" in w for w in rep.warnings)
    # draft mode turns the size rules into warnings
    assert any("need >= 90" in w for w in rep.warnings)


def test_lint_strict_size_rules_fail(tmp_path):
    rep = lint(write_sample_golden(tmp_path / "golden_vsample.jsonl"), sample_corpus(), LintConfig())
    assert not rep.ok
    assert any("need >= 12" in e for e in rep.errors)


def test_lint_catches_copied_wording_missing_passage_and_doc(tmp_path):
    rows = json.loads(json.dumps(SAMPLE_GOLDEN))
    rows[0]["question"] = (
        "Is a demo deposit account an account opened by a resident individual with a demo bank?"
    )
    rows[1]["gold"][0]["passage"] = "at least once every nine years for low risk customers"
    rows[4]["gold"][0]["document_id"] = "no-such-doc"
    rep = lint(_write(tmp_path, rows), sample_corpus(), LintConfig(draft=True))
    errs = "\n".join(rep.errors)
    assert "s001: question shares a" in errs
    assert "s002: gold[0] passage not found verbatim" in errs
    assert "'no-such-doc' not in the database" in errs


def test_lint_without_db_warns(tmp_path):
    rep = lint(write_sample_golden(tmp_path / "golden_vsample.jsonl"), None, LintConfig(draft=True))
    assert rep.ok and any("NOT verified" in w for w in rep.warnings)


def test_lint_reads_review_file(tmp_path):
    p = write_sample_golden(tmp_path / "golden_vsample.jsonl")
    (tmp_path / "review_vsample.jsonl").write_text(
        json.dumps({"id": "s001", "verdict": "pass"})
        + "\n"
        + json.dumps({"id": "s002", "verdict": "fix"})
        + "\n"
    )
    rep = lint(p, sample_corpus(), LintConfig(draft=True))
    assert any("not 'pass'" in e and "s002" in e for e in rep.errors)


def test_reconstruct_with_overlapping_offsets():
    text = "alpha beta gamma delta epsilon"
    a = CorpusChunk(1, "d", 0, [], text[0:16], 3, char_start=0, char_end=16)  # "alpha beta gamma"
    b = CorpusChunk(2, "d", 1, [], text[11:], 3, char_start=11, char_end=len(text))  # "gamma delta epsilon"
    assert reconstruct_text([b, a])[0] == text
    assert passage_in_document("beta  gamma\ndelta", [a, b])  # straddles, found only via the overlay
