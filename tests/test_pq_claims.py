# -*- coding: utf-8 -*-
"""tests/test_pq_claims.py — the sanctioned claim-creation writer.

The defect this file pins: after intake confirms `task_spec.primary_questions`
nothing creates the PQ-answering claim rows, and no sanctioned register face
can — `ws_yaml set/append` is scalar-only (a mapping row is refused by
`_coerce`), and hand-editing is refused by the single-writer guard on both the
file face (canonical round-trip) and the Bash face (write-intent). The
orchestrator therefore reverse-engineered the register schema from source and
hand-edited the register — the failure class this writer removes.

Contract under test (`pq_claims.create_claim` / `mint_pq_claims` /
`seed_from_task_spec`):

  - one OPEN claim per unanswered primary question, linked by
    `answers_question`;
  - the row carries exactly the established claim shape — the init scaffold
    seed's field set and order (byte-level against the canonical rendering) —
    plus the PQ link; nothing is invented and no field is dropped;
  - the id continues the register's single ID grammar (C-004 after C-003,
    width preserved);
  - an undeclared PQ id refuses loudly and writes nothing; a status word
    outside status_defs' vocabulary refuses loudly;
  - the write is the ws_yaml single-writer rendering (canonical_dump body,
    leading comment header preserved) and atomic;
  - idempotent: a second mint is a byte-identical no-op, an existing OPEN
    answering claim is never duplicated, and a RETRACTED answer no longer
    counts (the retraction semantics every readiness reader uses);
  - the loop's decision turn seeds unanswered PQs BEFORE it judges the ref
    set — a fresh workspace otherwise reads refs-empty and exits with zero
    claims and zero dispatch;
  - a seeded claim composes with the decision-context slice readiness
    (dependency closure: terminal parent = ready, absent parent = blocked).
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pq_claims as pq  # noqa: E402
import event_loop  # noqa: E402
from ws_yaml import canonical_dump  # noqa: E402

PQ_CLAIMS_CLI = SCRIPTS / "pq_claims.py"

# The canonical task_spec shape the intake confirm writes: primary_questions
# items are {id, need} mappings (the need string is the question text).
PQS = [
    {"id": "q1", "need": "which parameter carries the signature"},
    {"id": "q2", "need": "what mutates the signature before signing"},
    {"id": "q3", "need": "does a re-implementation reproduce the capture"},
]


def _load_init_module():
    """kunglao-init.py is hyphen-named — load it by path (house pattern)."""
    spec = importlib.util.spec_from_file_location(
        "kunglao_init_pq_seed_under_test", SCRIPTS / "kunglao-init.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_claims() -> list[dict]:
    """The init scaffold seeds — the C-001 field set this writer must match."""
    return _load_init_module().seed_claims(
        "sample.exe", "android", "ab" * 32)


def _ws(tmp_path: Path, pqs: list | None = PQS,
        claims: list[dict] | None = None) -> Path:
    """A workspace with the structural seed register + a confirmed task_spec."""
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    if claims is None:
        claims = _seed_claims()
    (ws / "claim-register.yaml").write_text(
        canonical_dump({"claims": claims}), encoding="utf-8")
    if pqs is not None:
        (ws / "task_spec.yaml").write_text(
            yaml.safe_dump({"primary_questions": pqs},
                           allow_unicode=True, sort_keys=False),
            encoding="utf-8")
    return ws


def _claims(ws: Path) -> list[dict]:
    doc = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8"))
    return doc.get("claims") or []


# --------------------------------------------------------------------------
# The mint: N PQs -> N OPEN claims with the PQ link
# --------------------------------------------------------------------------

def test_mint_pq_claims_mints_one_open_claim_per_primary_question(tmp_path):
    # Arrange
    ws = _ws(tmp_path)

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert: one OPEN claim per PQ, in question order, ids in register order
    assert [(r["id"], r["answers_question"], r["status"]) for r in minted] \
        == [("C-004", "q1", "OPEN"), ("C-005", "q2", "OPEN"),
            ("C-006", "q3", "OPEN")]
    assert [(c["id"], c.get("answers_question")) for c in _claims(ws)[-3:]] \
        == [("C-004", "q1"), ("C-005", "q2"), ("C-006", "q3")]


def test_minted_row_is_the_seed_shape_plus_the_pq_link_byte_for_byte(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    seed_row = _seed_claims()[0]
    seed_doc_claims = _seed_claims()

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert: the field SET and ORDER are the C-001 seed's, plus the link
    assert list(minted[0].keys()) == list(seed_row.keys()) + [
        "answers_question"]
    # and the canonical bytes of the written register are exactly the
    # seed claims followed by the seed-shaped rows
    expected_row_1 = {
        "id": "C-004", "status": "OPEN", "claim_class": "analysis",
        "boundary_type": "observation", "evidence_tier_attempted": 0,
        "promotion_attempts": 0, "depends_on": [], "evidence": "",
        "title": PQS[0]["need"], "answers_question": "q1"}
    expected_row_2 = {
        "id": "C-005", "status": "OPEN", "claim_class": "analysis",
        "boundary_type": "observation", "evidence_tier_attempted": 0,
        "promotion_attempts": 0, "depends_on": [], "evidence": "",
        "title": PQS[1]["need"], "answers_question": "q2"}
    expected_row_3 = {
        "id": "C-006", "status": "OPEN", "claim_class": "analysis",
        "boundary_type": "observation", "evidence_tier_attempted": 0,
        "promotion_attempts": 0, "depends_on": [], "evidence": "",
        "title": PQS[2]["need"], "answers_question": "q3"}
    expected = canonical_dump({"claims": seed_doc_claims + [
        expected_row_1, expected_row_2, expected_row_3]})
    text = (ws / "claim-register.yaml").read_text(encoding="utf-8")
    assert text.endswith(expected)
    # the prefix above the canonical body is comment lines only (the
    # single-writer byte contract ws_yaml itself renders)
    head = text[:len(text) - len(expected)]
    assert all(ln.startswith("#") for ln in head.splitlines()), head


def test_mint_pq_claims_is_a_byte_identical_no_op_on_rerun(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    pq.mint_pq_claims(ws)
    after_first = (ws / "claim-register.yaml").read_text(encoding="utf-8")

    # Act
    second = pq.mint_pq_claims(ws)

    # Assert
    assert second == []
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") \
        == after_first


def test_mint_with_no_task_spec_seeds_nothing(tmp_path):
    # Arrange: an initialized workspace with no declared questions
    ws = _ws(tmp_path, pqs=None)

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert
    assert minted == []
    assert len(_claims(ws)) == len(_seed_claims())


def test_retracted_answer_claim_does_not_count_as_answered(tmp_path):
    # Arrange: the only claim answering q1 was withdrawn — a retraction no
    # longer answers its question, so q1 is re-seeded
    claims = _seed_claims() + [
        {"id": "C-004", "status": "RETRACTED", "answers_question": "q1"}]
    ws = _ws(tmp_path, pqs=PQS[:1], claims=claims)

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert
    assert [(r["id"], r["answers_question"]) for r in minted] \
        == [("C-005", "q1")]


# --------------------------------------------------------------------------
# Refusals: undeclared PQ ids and status-vocabulary violations
# --------------------------------------------------------------------------

def test_create_claim_refuses_an_undeclared_question_id(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    before = (ws / "claim-register.yaml").read_text(encoding="utf-8")

    # Act / Assert: the refusal names the id and the declared set
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="answer q9", answers_question="q9")
    assert "q9" in str(exc.value)
    assert "q1" in str(exc.value)  # declared ids are listed
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") == before


def test_create_claim_refuses_a_status_outside_the_vocabulary(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    before = (ws / "claim-register.yaml").read_text(encoding="utf-8")

    # Act / Assert
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="answer q1", answers_question="q1",
                        status="DONE")
    assert "DONE" in str(exc.value)
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") == before


def test_create_claim_refuses_without_a_register(tmp_path):
    # Arrange: PQs declared, but init never scaffolded the register
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "task_spec.yaml").write_text(
        yaml.safe_dump({"primary_questions": PQS[:1]},
                       allow_unicode=True, sort_keys=False),
        encoding="utf-8")

    # Act / Assert: the writer never invents a register
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="answer q1", answers_question="q1")
    assert "claim-register.yaml" in str(exc.value)
    assert not (ws / "claim-register.yaml").exists()


def test_create_claim_refuses_an_empty_title(tmp_path):
    # Arrange
    ws = _ws(tmp_path)

    # Act / Assert
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="  ", answers_question="q1")
    assert "title" in str(exc.value)


def test_create_claim_refuses_a_register_whose_claims_field_is_not_a_list(
        tmp_path):
    # Arrange: a broken register shape — rewriting it would silently drop
    # whatever the claims field carries
    ws = _ws(tmp_path)
    (ws / "claim-register.yaml").write_text(
        "claims:\n  C-001:\n    status: OPEN\n", encoding="utf-8")
    before = (ws / "claim-register.yaml").read_text(encoding="utf-8")

    # Act / Assert
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="answer q1", answers_question="q1")
    assert "not a list" in str(exc.value)
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") == before


def test_create_claim_refuses_an_unparseable_register(tmp_path):
    # Arrange: a torn register (the corruption class this writer must
    # never rewrite over)
    ws = _ws(tmp_path)
    corrupt = "claims:\n  - id: C-004\n    evidence: x): y\n"
    (ws / "claim-register.yaml").write_text(corrupt, encoding="utf-8")

    # Act / Assert
    with pytest.raises(pq.ClaimCreationError) as exc:
        pq.create_claim(ws, title="answer q1", answers_question="q1")
    assert "unparseable" in str(exc.value)
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") == corrupt


# --------------------------------------------------------------------------
# Idempotence at the single-claim face
# --------------------------------------------------------------------------

def test_create_claim_is_idempotent_on_an_open_answering_claim(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    first = pq.create_claim(ws, title="answer q1", answers_question="q1")
    after_first = (ws / "claim-register.yaml").read_text(encoding="utf-8")

    # Act: a second create for the same question returns the SAME row
    second = pq.create_claim(ws, title="a reworded duplicate",
                             answers_question="q1")

    # Assert
    assert second["id"] == first["id"] == "C-004"
    assert (ws / "claim-register.yaml").read_text(encoding="utf-8") \
        == after_first


# --------------------------------------------------------------------------
# The single ID grammar: continuation + width
# --------------------------------------------------------------------------

def test_seeded_id_continues_the_register_grammar_c004_after_c003(tmp_path):
    # Arrange: C-001..C-003 present
    ws = _ws(tmp_path)

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert
    assert [r["id"] for r in minted] == ["C-004", "C-005", "C-006"]


def test_id_grammar_preserves_the_register_width(tmp_path):
    # Arrange: a register already past three digits keeps its width
    claims = _seed_claims()[:1] + [
        {"id": "C-010", "status": "OPEN", "title": "existing work"}]
    ws = _ws(tmp_path, pqs=PQS[:1], claims=claims)

    # Act
    minted = pq.mint_pq_claims(ws)

    # Assert
    assert [r["id"] for r in minted] == ["C-011"]


# --------------------------------------------------------------------------
# The single-writer byte discipline: the leading comment header survives
# --------------------------------------------------------------------------

def test_register_comment_header_survives_the_mint(tmp_path):
    # Arrange: the init register header (the [initialized] marker + the
    # template stamp ride the leading comment block)
    ws = _ws(tmp_path)
    header = ("# [initialized] kunglao-init state_hash=deadbeef seeds=3 "
              "sample=sample.exe\n"
              "# sha256=" + "ab" * 32 + " ts=2026-01-01T00:00:00Z\n"
              "# kunglao_template_version: 9.9.9\n")
    reg = ws / "claim-register.yaml"
    reg.write_text(header + reg.read_text(encoding="utf-8"),
                   encoding="utf-8")

    # Act
    pq.mint_pq_claims(ws)

    # Assert: header verbatim, body exactly canonical_dump of the document
    text = reg.read_text(encoding="utf-8")
    assert text.startswith(header)
    assert text[len(header):] == canonical_dump(yaml.safe_load(text))


# --------------------------------------------------------------------------
# The loop's decide face seeds before the ref-set judgment
# --------------------------------------------------------------------------

def _noop(ws, action, state):
    return None


_EXECUTORS = {arm: _noop for arm in event_loop.ACTION_SPACE}


def test_decision_step_seeds_unanswered_pqs_before_the_refs_exit(
        tmp_path, monkeypatch):
    # Arrange: an armed loop on a workspace whose only claims are terminal —
    # before the seed, terminal() reads refs-empty and the turn exits with
    # zero claims and zero dispatch. decide_chain is stubbed out of the
    # assertion: this test pins the seeding order, not the chain machinery.
    ws = _ws(tmp_path)
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    monkeypatch.setattr(event_loop, "decide_chain",
                        lambda ws, state, executors: False)

    # Act
    reason = event_loop._decision_step(ws, state, policy, dict(_EXECUTORS))

    # Assert: the PQ claims exist and the turn did not exit refs-empty
    assert [(c["id"], c.get("answers_question")) for c in _claims(ws)[-3:]] \
        == [("C-004", "q1"), ("C-005", "q2"), ("C-006", "q3")]
    assert reason is None
    assert not state.refs_empty()


def test_decision_step_emits_the_seeding_event_once(tmp_path, monkeypatch):
    # Arrange
    ws = _ws(tmp_path)
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    monkeypatch.setattr(event_loop, "decide_chain",
                        lambda ws, state, executors: False)
    import kunglao_log
    actions: list[str] = []
    monkeypatch.setattr(
        kunglao_log, "emit",
        lambda ws, actor, action, **kw: actions.append(action))

    # Act: two decision turns — the second has nothing left to seed
    event_loop._decision_step(ws, state, policy, dict(_EXECUTORS))
    event_loop._decision_step(ws, state, policy, dict(_EXECUTORS))

    # Assert: one seeding row total (no per-turn spam)
    assert actions.count("pq_claims_minted") == 1


# --------------------------------------------------------------------------
# Compose with the decision-context slice readiness
# --------------------------------------------------------------------------

def test_seeded_claim_reads_ready_when_its_parent_is_terminal(tmp_path):
    # Arrange: the seeded claim depends on the terminal scaffold seed
    ws = _ws(tmp_path)
    minted = pq.mint_pq_claims(ws)[0]
    (ws / "claim_deps.yaml").write_text(
        canonical_dump({"depends_on": {minted["id"]: ["C-001"]}}),
        encoding="utf-8")

    # Act
    from rlvr import decision_context
    slice_doc = decision_context.build_slice(ws, minted["id"])

    # Assert
    assert slice_doc["dependencies"] == {
        "ready": True, "blocked_by": [], "open_parents": 0}


def test_seeded_claim_reads_blocked_when_its_parent_is_absent(tmp_path):
    # Arrange: fail-closed readiness — an absent parent cannot be shown
    # terminal, so the seeded claim reads blocked
    ws = _ws(tmp_path)
    minted = pq.mint_pq_claims(ws)[0]
    (ws / "claim_deps.yaml").write_text(
        canonical_dump({"depends_on": {minted["id"]: ["C-099"]}}),
        encoding="utf-8")

    # Act
    from rlvr import decision_context
    slice_doc = decision_context.build_slice(ws, minted["id"])

    # Assert
    assert slice_doc["dependencies"]["ready"] is False
    assert slice_doc["dependencies"]["blocked_by"] == ["C-099"]


# --------------------------------------------------------------------------
# The CLI face the orchestrator instruction surface names
# --------------------------------------------------------------------------

def _cli(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PQ_CLAIMS_CLI), str(ws), *args],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        errors="replace")


def test_cli_mint_pq_seeds_and_reports(tmp_path):
    # Arrange
    ws = _ws(tmp_path)

    # Act
    r = _cli(ws, "mint-pq")

    # Assert
    assert r.returncode == 0, r.stderr
    assert "C-004" in r.stdout and "C-006" in r.stdout
    assert [c["id"] for c in _claims(ws)[-3:]] == ["C-004", "C-005", "C-006"]


def test_cli_mint_pq_rerun_reports_nothing_to_mint(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    _cli(ws, "mint-pq")

    # Act
    r = _cli(ws, "mint-pq")

    # Assert
    assert r.returncode == 0, r.stderr
    assert "nothing to mint" in r.stdout.lower()


def test_cli_create_refuses_an_undeclared_pq(tmp_path):
    # Arrange
    ws = _ws(tmp_path)

    # Act
    r = _cli(ws, "create", "--title", "answer q9",
             "--answers-question", "q9")

    # Assert: loud refusal on stderr, exit 2, nothing written
    assert r.returncode == 2
    assert "q9" in r.stderr
    assert [c["id"] for c in _claims(ws)] == ["C-001", "C-002", "C-003"]
