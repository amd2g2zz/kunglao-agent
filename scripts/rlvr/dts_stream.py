# -*- coding: utf-8 -*-
"""rlvr/dts_stream.py — the continuous decision draw stream.

The sampler's draws move in one direction only: a decision takes the
next slot of a workspace-persisted stream, so two decisions inside the
same round never replay the same draws (the frozen-seed defect), while
an explicit seed still pins a reproducible draw sequence.

Three components ride the one stream state (``runs/.dts-stream.json``,
schema ``dts-stream/1``):

  * ``DecisionStream`` — the workspace stream state: the decision
    counter, the frozen-detector reseed epoch and the cold-start
    rotation bag. ``next_draw`` mints one decision's ``DrawContext``:
    an explicit seed bypasses the counter (the reproducibility pin), an
    injected rng is used as-is (the test/composition seam), otherwise
    the stream advances: decision 0 at epoch 0 IS the per-round seed
    bytes (the pre-change baseline), every later decision mixes the
    round seed with the decision counter and the reseed epoch.
  * ``RotationBag`` — cold-start shuffle-dedup rotation: a persisted
    permutation consumed without replacement; a new permutation is drawn
    only when the bag is exhausted (never a fixed order, never an
    independent redraw).
  * ``frozen_markers`` / ``dispose_frozen_markers`` — the consumer of
    the frozen-sampling detector: a detected marker window re-seeds the
    stream (reseed epoch increments) and emits one
    ``sampler.frozen-reseeded`` event per new window (detection ->
    disposal closed).

Pure stdlib; the only workspace write is the atomic stream-state file
(the one durable arm of the draw stream).
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from kunglao_log import warn

STREAM_SCHEMA = "dts-stream/1"
STREAM_REL = Path("runs") / ".dts-stream.json"
#: the event kind a frozen-marker disposal emits (declared in the event
#: taxonomy; no issue numbers here — provenance lives in the tracker)
FROZEN_RESSEEDED_KIND = "sampler.frozen-reseeded"
#: the rank-feeds event log the frozen detector scans
_RANK_LOG_GLOB = "kunglao-*.jsonl"
_RANK_LOG_DIR = Path("runs") / "logs"


def stream_seed_int(base_bits: int, decision: int, epoch: int) -> int:
    """The stream seed material for (round seed bits, decision counter,
    reseed epoch): a sha256 digest folded to a 64-bit int — the counter
    and the epoch each move the whole stream."""
    payload = f"{int(base_bits)}:{int(decision)}:{int(epoch)}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


@dataclass(frozen=True)
class DrawContext:
    """One decision's draw context: the rng, its provenance, the decision
    counter slot and the reseed epoch."""
    rng: random.Random
    stream: str            # explicit-seed | injected-rng | continuous-stream
    decision: int | None
    epoch: int
    explicit: bool = False

    @property
    def sampler_block(self) -> dict:
        """The receipt's sampler-provenance block (no posterior numbers)."""
        return {"stream": self.stream, "decision": self.decision,
                "reseed_epoch": int(self.epoch),
                "continuous": self.stream == "continuous-stream"}


class DecisionStream:
    """The workspace-scoped continuous draw stream (see module doc).

    ``emit`` defaults to the event loop's log-first emit path; tests
    inject a sink. Loads are fail-open to an empty state (a dirty state
    file never bricks a decision — the stream restarts at decision 0)."""

    def __init__(self, ws: Path | str, *,
                 emit: Callable[[str, dict], Any] | None = None,
                 seed_source: Callable[[Path], tuple[random.Random, int]] | None = None):
        self.ws = Path(ws)
        self._emit = emit
        self._seed_source = seed_source or self._default_seed_source

    @staticmethod
    def _default_seed_source(ws: Path) -> tuple[random.Random, int]:
        from rlvr import q_cells  # lazy: the shared per-round seed face
        return q_cells.q_cells_seed_state(ws)

    @property
    def state_path(self) -> Path:
        return self.ws / STREAM_REL

    def load(self) -> dict:
        """The persisted stream state (schema-checked, fail-open empty)."""
        try:
            doc = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._empty_state()
        if not isinstance(doc, dict) or doc.get("schema") != STREAM_SCHEMA:
            return self._empty_state()
        bag = doc.get("bag")
        return {
            "schema": STREAM_SCHEMA,
            "decisions": self._nonneg(doc.get("decisions")),
            "reseed_epoch": self._nonneg(doc.get("reseed_epoch")),
            "frozen_windows": self._nonneg(doc.get("frozen_windows")),
            "bag": dict(bag) if isinstance(bag, dict) else {},
        }

    @staticmethod
    def _empty_state() -> dict:
        return {"schema": STREAM_SCHEMA, "decisions": 0,
                "reseed_epoch": 0, "frozen_windows": 0, "bag": {}}

    @staticmethod
    def _nonneg(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            return 0
        return max(0, int(value))

    def save(self, doc: Mapping[str, Any]) -> None:
        """Persist the stream state atomically (missing parent created)."""
        payload = json.dumps(dict(doc), ensure_ascii=False,
                             sort_keys=True)
        try:
            from _common import atomic_write_text  # lazy shared leaf
            atomic_write_text(self.state_path, payload)
        except (ImportError, OSError, ValueError) as exc:
            warn("rlvr.dts_stream.save", f"{type(exc).__name__}: {exc}")

    # -- the draw stream -------------------------------------------------

    def next_draw(self, *, seed: int | None = None,
                  rng: random.Random | None = None) -> DrawContext:
        """Mint one decision's draw context.

        Explicit seed -> a fresh Random(seed), the counter untouched (the
        reproducibility pin). Injected rng -> used as-is (composition
        seam). Otherwise the continuous stream: dispose a frozen marker
        window first (a resize bumps the epoch), then advance the
        decision counter."""
        if seed is not None:
            return DrawContext(random.Random(int(seed)), "explicit-seed",
                               None, 0, True)
        if rng is not None:
            return DrawContext(rng, "injected-rng", None, 0, False)
        self.dispose_frozen_markers()
        doc = self.load()
        decision = int(doc["decisions"])
        reseed_epoch = int(doc["reseed_epoch"])
        base_rng, _round = self._seed_source(self.ws)
        if decision == 0 and reseed_epoch == 0:
            draw_rng = base_rng  # the pre-change per-round seed bytes
        else:
            draw_rng = random.Random(
                stream_seed_int(base_rng.getrandbits(64), decision,
                                reseed_epoch))
        doc["decisions"] = decision + 1
        self.save(doc)
        return DrawContext(draw_rng, "continuous-stream", decision,
                           reseed_epoch)

    # -- cold-start rotation ---------------------------------------------

    def rotation_pick(self, claims: Iterable[str], ctx: DrawContext) -> str:
        """Pick the next cold-start claim.

        Continuous stream -> the persisted shuffle bag (consume without
        replacement; reshuffle only when exhausted). Explicit seed or
        injected rng -> a seed-keyed permutation pick (replayable, never
        touches the persisted bag)."""
        ordered = sorted({str(c) for c in claims if str(c)})
        if not ordered:
            raise ValueError("rotation_pick: empty claim set")
        if ctx.explicit or ctx.stream == "injected-rng":
            order = list(ordered)
            ctx.rng.shuffle(order)
            return order[0]
        doc = self.load()
        bag = doc.get("bag") if isinstance(doc.get("bag"), dict) else {}
        order = [str(x) for x in bag.get("order") or []]
        pos = self._nonneg(bag.get("pos"))
        bag_epoch = self._nonneg(bag.get("epoch"))
        if sorted(order) != ordered or pos >= len(order):
            order = list(ordered)
            ctx.rng.shuffle(order)
            pos = 0
            bag_epoch += 1
        chosen = order[pos]
        doc["bag"] = {"epoch": bag_epoch, "order": order, "pos": pos + 1}
        self.save(doc)
        return chosen

    # -- frozen detector disposal -----------------------------------------

    def dispose_frozen_markers(self) -> dict:
        """Consume the frozen-sampling detector: every new marker window
        bumps the reseed epoch and emits one sampler.frozen-reseeded
        event. Idempotent per window (the disposed window count is
        persisted)."""
        marks = frozen_markers(self.ws)
        doc = self.load()
        done = int(doc.get("frozen_windows") or 0)
        if len(marks) <= done:
            return {"reseeded": False, "windows": len(marks),
                    "reseed_epoch": int(doc.get("reseed_epoch") or 0)}
        new_marks = marks[done:]
        reseed_epoch = int(doc.get("reseed_epoch") or 0) + len(new_marks)
        doc["reseed_epoch"] = reseed_epoch
        doc["frozen_windows"] = len(marks)
        self.save(doc)
        for mark in new_marks:
            self._emit_event(FROZEN_RESSEEDED_KIND, {
                "reason": "frozen-sampling marker fired — stream "
                          "re-seeded (round + decision counter axis)",
                "windows": len(marks),
                "reseed_epoch": reseed_epoch,
                "sampled": [sorted(mark.get("rounds") or [])],
            })
        return {"reseeded": True, "windows": len(marks),
                "reseed_epoch": reseed_epoch}

    def _emit_event(self, kind: str, detail: dict) -> None:
        if self._emit is not None:
            self._emit(kind, detail)
            return
        _loop_emit(self.ws, kind, detail)


def _loop_emit(ws: Path, kind: str, detail: dict) -> None:
    """The default emit: the event loop's log-first append (lazy import —
    the stream is imported by the sampler the loop itself calls)."""
    try:
        import event_loop  # lazy: cycle-breaking seam
        event_loop.emit(ws, kind, detail)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open: telemetry never gates
        warn("rlvr.dts_stream.emit", f"{type(exc).__name__}: {exc}")


def _rank_feed_rows(ws: Path) -> list[dict]:
    """The rank-feeds event tail (day-file name order, line order —
    the detector's chronological read face)."""
    ldir = Path(ws) / _RANK_LOG_DIR
    if not ldir.is_dir():
        return []
    import kunglao_log  # lazy: tolerant jsonl reader
    rows: list[dict] = []
    try:
        paths = sorted(ldir.glob(_RANK_LOG_GLOB))
    except OSError:
        return []
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rows.extend(e for e in kunglao_log.iter_jsonl(text.splitlines())
                    if isinstance(e, dict))
    return rows


def frozen_markers(ws: Path | str) -> list[dict]:
    """The frozen-sampling marker windows over the workspace tail
    (delegates to the detector's pure tail function)."""
    from priority_ratio import frozen_sampling_markers  # lazy: detector leaf
    return frozen_sampling_markers(_rank_feed_rows(Path(ws)))


def decision_draw(ws: Path | str, *, seed: int | None = None,
                  rng: random.Random | None = None,
                  emit: Callable[[str, dict], Any] | None = None
                  ) -> DrawContext:
    """Shorthand: one decision's draw context from the workspace stream
    (the seam the family / plan samplers thread)."""
    return DecisionStream(ws, emit=emit).next_draw(seed=seed, rng=rng)
