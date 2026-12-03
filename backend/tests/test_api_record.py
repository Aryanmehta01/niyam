"""The sample recorder: pure helpers, and its refusal to overwrite an existing sample set."""

from __future__ import annotations

import json

from niyam.api import record


def test_slugify_and_question_loading(tmp_path):
    assert (
        record.slugify("How often must KYC be updated for a high-risk customer?")
        == "how-often-must-kyc-be-updated-for"
    )
    assert record.slugify("₹₹₹ ???") == "question"
    plain = tmp_path / "q.txt"
    plain.write_text(
        "# comment\nWhat is the cooling-off period?\n\n  What is   the cooling-off period?  \nWhat is the cooling-off period for loans under seven days?\n"
    )
    as_json = tmp_path / "q.json"
    as_json.write_text(
        json.dumps(
            [
                "What is a small PPI?",
                {"question": "Who appoints the ombudsman?", "slug": "Ombudsman Appointment"},
            ]
        )
    )
    questions = record.load_questions(["What is a small PPI?"], [plain, as_json])
    assert [q["slug"] for q in questions] == [
        "what-is-a-small-ppi",
        "what-is-the-cooling-off-period",
        "what-is-the-cooling-off-period-for",
        "ombudsman-appointment",
    ]
    assert (
        questions[1]["question"] == "What is the cooling-off period?"
    )  # whitespace normalised, duplicate dropped
    same_slug = record.load_questions(["Is it allowed, yes?", "Is it allowed: yes!"], [])
    assert [q["slug"] for q in same_slug] == ["is-it-allowed-yes", "is-it-allowed-yes-2"]


def test_parse_sse_ignores_pings_and_joins_data_lines():
    lines = [
        ": ping",
        "",
        "event: stage",
        'data: {"name": "bm25"}',
        "",
        "event: token",
        "data: {",
        'data: "text": "a"}',
        "",
        "data: bare",
        "",
        "event: final",
        'data: {"x": 1}',
    ]
    assert list(record.parse_sse(lines)) == [
        ("stage", '{"name": "bm25"}'),
        ("token", '{\n"text": "a"}'),
        ("message", "bare"),
        ("final", '{"x": 1}'),
    ]


def test_chunk_ids_of_collects_everything_the_ui_can_open():
    events = [
        {
            "event": "stage",
            "data": {
                "name": "bm25",
                "hits": [{"chunk_id": 1, "document_id": "a"}, {"chunk_id": 2, "document_id": "b"}],
                "ms": 1,
            },
        },
        {
            "event": "context",
            "data": {"chunks": [{"chunk_id": 2, "document_id": "b"}, {"chunk_id": 3, "document_id": "b"}]},
        },
        {"event": "token", "data": {"text": "x"}},
        {"event": "final", "data": {"citations": [{"chunk_id": 3, "document_id": "b"}]}},
    ]
    assert record.chunk_ids_of(events) == ({1, 2, 3}, {"a", "b"})


def test_pacer_spaces_requests():
    now, slept = [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    pacer = record.Pacer(rpm=10, sleep=sleep, clock=lambda: now[0])
    pacer.wait()
    now[0] += 2.0
    pacer.wait()
    pacer.wait()
    assert slept == [4.0, 6.0]


def test_refuses_to_overwrite_an_existing_sample_set(tmp_path, capsys):
    out = tmp_path / "samples"
    out.mkdir()
    (out / "health.json").write_text('{"_placeholder": true}')
    code = record.main(["--base-url", "http://127.0.0.1:9", "-q", "x?", "--out", str(out)])
    assert code == 2 and "--replace" in capsys.readouterr().err
    assert (out / "health.json").read_text() == '{"_placeholder": true}'


def test_a_failed_recording_leaves_the_existing_set_untouched(tmp_path, capsys):
    out = tmp_path / "samples"
    out.mkdir()
    (out / "health.json").write_text('{"_placeholder": true}')
    code = record.main(
        ["--base-url", "http://127.0.0.1:9", "-q", "x?", "--out", str(out), "--replace"]
    )  # nothing listens there
    assert code == 1 and "nothing was changed" in capsys.readouterr().err
    assert (out / "health.json").read_text() == '{"_placeholder": true}' and not (
        tmp_path / "samples.recording"
    ).exists()
