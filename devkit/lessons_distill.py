#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lessons_distill.py — the rare "meditate" distill pass (issue 1323).

The deterministic helper for the distill pass of the dev learning loop
(devkit/docs/development-standard.md §11.7): given the repo-external
lessons ledger (devkit/lessons.py), it

  * gates on a threshold of accumulated lessons (default 12):
    `status` exits 3 = DUE when the ledger count reaches it;
  * clusters repeated classes — lessons sharing normalized content
    tokens (len >= 4, stopwords dropped), plus exact duplicates for
    tokenless text — and classifies each repeated class as
      - `gate`      (dominant source gate/ci): mechanical class — a
        gate/pin card proposal;
      - `principle` (dominant kind idea): a named principle;
      - `norm`      (everything else): a norm line proposal for
        devkit/docs/development-standard.md;
  * prunes stale entries (older than --stale-days, default 7, against
    the injectable clock) from the ledger on the pass;
  * updates the curated in-repo principles document
    (devkit/docs/principles.md) — ONLY this pass writes it: entries
    whose consumed-by anchors do not resolve to an existing repo path
    are dropped, new principle-class proposals are appended with a
    pending anchor, and existing class keys are never duplicated.

`candidates` is the read-only digest (deterministic JSON, sorted keys);
`pass` performs the mechanical part of the one bounded agent run (prune
+ principles update + proposal rendering). The bounded agent curates the
proposals (norm line into the standard, gate card into a gate/pin, named
principle into a consumer anchor) inside that same run.

CLI:
  status      [--ledger PATH] [--threshold N] [--now ISO]   exit 0 / 3 DUE
  candidates  [--ledger PATH] [--threshold N] [--now ISO]   JSON digest
  pass        [--ledger PATH] [--threshold N] [--stale-days N]
              [--min-count N] [--now ISO]
              [--principles PATH] [--proposals PATH] [--repo-root PATH]

Exit codes mirror the devkit family: 0 pass / 1 REFUSE (below threshold,
invalid record) / 2 unverifiable (unreadable or malformed ledger,
write failure, usage error) / 3 DUE (status: threshold reached).

Decision disclosure: threshold default 12 lessons (one bounded run per
accumulated batch, never per session/cycle); stale threshold default 7
days (calibrated on the repo's merge history: 48 PRs in the 18 days to
2027-01-02, ~2.7/day, a campaign phase 4-9 days — a week is ~19 merges);
repeated-class min count default 2; token length >= 4 and a small
English stopword list; class key = up to 3 top shared tokens.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

_DEVKIT_DIR = Path(__file__).resolve().parent
if str(_DEVKIT_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVKIT_DIR))
from lessons import (  # noqa: E402
    KINDS,
    SOURCES,
    AtomicWriter,
    Lesson,
    LessonsLog,
    RecordRefusedError,
    UnverifiableError,
    parse_ts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "dev-lessons-distill/1"
PRINCIPLES_REL = Path("devkit") / "docs" / "principles.md"
#: Calibrated on the repo's own merge history (2026-12-15..2027-01-02:
#: 48 PRs / 18 days ~= 2.7 merges/day, sprint days up to 10/day; a
#: campaign phase is 4-9 days; closeouts capture 1-3 lessons each):
#: a 7-day stale horizon is one full week (~19 merges); 12 lessons is
#: roughly one phase's low-end capture (one bounded pass every few days).
DEFAULT_THRESHOLD = 12
DEFAULT_STALE_DAYS = 7
DEFAULT_MIN_COUNT = 2
MECHANICAL_SOURCES = ("gate", "ci")
MIN_TOKEN_LEN = 4
KEYWORD_LIMIT = 3
#: pending / empty markers never count as a consumption anchor
PENDING_ANCHORS = frozenset({"", "pending", "none", "-", "todo"})
CONSUMED_BY_RE = re.compile(
    r"\s*(?:—|--)\s*consumed-by:\s*", re.IGNORECASE)
CLASS_TAG_RE = re.compile(r"\s*\[class:\s*([A-Za-z0-9_-]+)\]\s*$")
ENTRY_RE = re.compile(r"^\s*(\d+)\.\s+(.*)$")
DROPPED_CLASSES_RE = re.compile(
    r"^\s*<!--\s*dropped-classes:\s*(.*?)\s*-->\s*$")
TOKEN_RE = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset({
    "about", "after", "again", "against", "also", "always", "another",
    "been", "before", "being", "between", "both", "cannot", "could",
    "did", "does", "doing", "done", "down", "during", "each", "from",
    "further", "have", "having", "here", "into", "itself", "just",
    "less", "like", "made", "make", "many", "more", "most", "much",
    "must", "never", "only", "onto", "other", "ours", "ourselves",
    "over", "same", "should", "some", "such", "than", "that", "their",
    "theirs", "them", "themselves", "then", "there", "these", "they",
    "this", "those", "through", "under", "until", "very", "want",
    "were", "what", "when", "where", "whether", "which", "while",
    "will", "with", "would", "your", "yours", "yourself",
})

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2
RC_DUE = 3

PRINCIPLES_HEADER = """# Principles — distilled devkit lessons

> Curated in-repo output of the lessons learn loop. Updated ONLY by the
> distill pass (`uv run python devkit/lessons_distill.py pass ...`) —
> never hand-edited.
>
> Rule: a principle nobody consumes is dropped at the next distill.
> Each entry names its consumption point(s) with `consumed-by: <anchor>`
> (an existing repo path: a gate, pin, test, or norm doc). An entry whose
> anchors do not resolve, or that still says `pending`, is pruned by the
> next pass. A dropped class is remembered in the footer
> (`dropped-classes`) and is not re-proposed while its evidence repeats.
> Mechanical principles are consumed by becoming gates/pins.
>
> Read on the dispatch/handoff path: dispatch briefs carry this path and
> the handoff 接 phase reads this list
> (devkit/docs/development-standard.md §1, §2, §5, §11.7).

<!-- entries: "N. <principle text> [class: <key>] — consumed-by: <repo-path>" -->
"""
PRINCIPLES_EMPTY = ("(no principles distilled yet — run the distill pass "
                    "when the ledger reaches its threshold)")

_PROPOSAL_ACTIONS = {
    "gate": ("action: add a gate or pin (test) that fails when this class "
             "recurs, then anchor the principle consumed-by that gate path."),
    "norm": ("action: add the proposed norm line to "
             "devkit/docs/development-standard.md."),
    "principle": ("action: record the named principle in "
                  "devkit/docs/principles.md and wire a consumer before "
                  "the next distill."),
}


class UnionFind:
    """Disjoint-set over lesson indexes for token-overlap components."""

    def __init__(self, size: int):
        self._parent = list(range(size))

    def find(self, item: int) -> int:
        parent = self._parent
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        root_left, root_right = self.find(left), self.find(right)
        if root_left != root_right:
            self._parent[root_right] = root_left


@dataclass(frozen=True)
class LessonCluster:
    """One repeated lesson class with its deterministic proposal class."""

    key: str
    keywords: tuple[str, ...]
    members: tuple[Lesson, ...]
    dominant_kind: str
    dominant_source: str
    proposal_kind: str
    representative: str

    @property
    def size(self) -> int:
        return len(self.members)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "size": self.size,
            "keywords": list(self.keywords),
            "dominant_kind": self.dominant_kind,
            "dominant_source": self.dominant_source,
            "proposal_kind": self.proposal_kind,
            "representative": self.representative,
            "members": [member.to_dict() for member in self.members],
        }


@dataclass(frozen=True)
class DistillPlan:
    """Read-only distill digest: threshold state, stale rows, classes."""

    lesson_count: int
    threshold: int
    due: bool
    stale: tuple[Lesson, ...]
    clusters: tuple[LessonCluster, ...]

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "lessons": self.lesson_count,
            "threshold": self.threshold,
            "due": self.due,
            "stale": [lesson.to_dict() for lesson in self.stale],
            "clusters": [cluster.to_dict() for cluster in self.clusters],
        }


class LessonClusterer:
    """Deterministic repeated-class clustering over lessons."""

    def __init__(self, *, min_count: int = DEFAULT_MIN_COUNT):
        if min_count < 2:
            raise ValueError("min_count must be >= 2 (a repeated class)")
        self.min_count = min_count

    @staticmethod
    def normalize(text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())

    @staticmethod
    def tokens(text: str) -> tuple[str, ...]:
        found: list[str] = []
        seen: set[str] = set()
        for raw in TOKEN_RE.findall(text.lower()):
            if len(raw) < MIN_TOKEN_LEN or raw in STOPWORDS or raw in seen:
                continue
            seen.add(raw)
            found.append(raw)
        return tuple(found)

    @staticmethod
    def classify(kind: str, source: str) -> str:
        if source in MECHANICAL_SOURCES:
            return "gate"
        if kind == "idea":
            return "principle"
        return "norm"

    @classmethod
    def text_key(cls, text: str) -> str:
        digest = hashlib.sha1(
            cls.normalize(text).encode("utf-8")).hexdigest()[:8]
        return f"text-{digest}"

    @staticmethod
    def _dominant(values: Sequence[str], vocabulary: tuple[str, ...]) -> str:
        counts = Counter(values)
        return max(
            vocabulary,
            key=lambda value: (counts.get(value, 0),
                               -vocabulary.index(value)))

    @staticmethod
    def _representative(members: Sequence[Lesson]) -> str:
        counts = Counter(member.text for member in members)
        first_index: dict[str, int] = {}
        for index, member in enumerate(members):
            first_index.setdefault(member.text, index)
        return min(counts, key=lambda text: (-counts[text],
                                             first_index[text]))

    def _token_groups(
            self, token_sets: Sequence[tuple[str, ...]]) -> list[tuple[int, ...]]:
        occurrences: dict[str, list[int]] = {}
        for index, tokens in enumerate(token_sets):
            for token in tokens:
                occurrences.setdefault(token, []).append(index)
        union = UnionFind(len(token_sets))
        for indexes in occurrences.values():
            if len(indexes) < self.min_count:
                continue
            for other in indexes[1:]:
                union.union(indexes[0], other)
        groups: dict[int, list[int]] = {}
        for index in range(len(token_sets)):
            groups.setdefault(union.find(index), []).append(index)
        return [tuple(sorted(indexes)) for indexes in groups.values()
                if len(indexes) >= self.min_count]

    def _exact_groups(self, rows: Sequence[Lesson],
                      covered: set[int]) -> list[tuple[int, ...]]:
        groups: dict[str, list[int]] = {}
        for index, row in enumerate(rows):
            if index in covered:
                continue
            groups.setdefault(self.normalize(row.text), []).append(index)
        return [tuple(indexes) for indexes in groups.values()
                if len(indexes) >= self.min_count]

    def _build_cluster(self, rows: Sequence[Lesson],
                       token_sets: Sequence[tuple[str, ...]],
                       indexes: tuple[int, ...],
                       used_keys: Counter) -> LessonCluster:
        members = tuple(rows[index] for index in indexes)
        counts: Counter[str] = Counter()
        for index in indexes:
            counts.update(token_sets[index])
        shared = sorted(
            ((token, count) for token, count in counts.items()
             if count >= self.min_count),
            key=lambda item: (-item[1], item[0]))
        keywords = tuple(token for token, _ in shared[:KEYWORD_LIMIT])
        if keywords:
            base_key = "-".join(keywords)
        else:
            base_key = self.text_key(members[0].text)
        used_keys[base_key] += 1
        key = (base_key if used_keys[base_key] == 1
               else f"{base_key}-{used_keys[base_key]}")
        dominant_kind = self._dominant(
            [member.kind for member in members], KINDS)
        dominant_source = self._dominant(
            [member.source for member in members], SOURCES)
        return LessonCluster(
            key=key,
            keywords=keywords,
            members=members,
            dominant_kind=dominant_kind,
            dominant_source=dominant_source,
            proposal_kind=self.classify(dominant_kind, dominant_source),
            representative=self._representative(members),
        )

    def clusters(
            self, lessons: Sequence[Lesson]) -> tuple[LessonCluster, ...]:
        rows = list(lessons)
        if len(rows) < self.min_count:
            return ()
        token_sets = [self.tokens(row.text) for row in rows]
        token_groups = self._token_groups(token_sets)
        covered = {index for group in token_groups for index in group}
        groups = [*token_groups, *self._exact_groups(rows, covered)]
        used_keys: Counter[str] = Counter()
        clusters = [self._build_cluster(rows, token_sets, indexes, used_keys)
                    for indexes in groups]
        clusters.sort(key=lambda cluster: (-cluster.size, cluster.key))
        return tuple(clusters)


class LessonsDistiller:
    """Builds the read-only distill plan from a lessons ledger."""

    def __init__(self, ledger: LessonsLog, *,
                 threshold: int = DEFAULT_THRESHOLD,
                 stale_days: int = DEFAULT_STALE_DAYS,
                 min_count: int = DEFAULT_MIN_COUNT,
                 now: datetime | None = None):
        if threshold < 1 or stale_days < 0:
            raise ValueError("threshold must be >= 1 and stale_days >= 0")
        self.ledger = ledger
        self.threshold = threshold
        self.stale_days = stale_days
        clock = now if now is not None else datetime.now(timezone.utc)
        if clock.tzinfo is None:
            raise ValueError("now must be a timezone-aware datetime")
        self.now = clock
        self.clusterer = LessonClusterer(min_count=min_count)

    def read(self) -> tuple[Lesson, ...]:
        return self.ledger.read()

    def stale_indexes(self, lessons: Sequence[Lesson]) -> tuple[int, ...]:
        cutoff = timedelta(days=self.stale_days)
        stale: list[int] = []
        for index, lesson in enumerate(lessons):
            ts = parse_ts(lesson.ts)
            if ts is not None and (self.now - ts) > cutoff:
                stale.append(index)
        return tuple(stale)

    def stale_lessons(self, lessons: Sequence[Lesson]) -> tuple[Lesson, ...]:
        return tuple(lessons[index]
                     for index in self.stale_indexes(lessons))

    def clusters(
            self, lessons: Sequence[Lesson]) -> tuple[LessonCluster, ...]:
        return self.clusterer.clusters(lessons)

    def plan(self, lessons: Sequence[Lesson] | None = None) -> DistillPlan:
        rows = self.read() if lessons is None else tuple(lessons)
        return DistillPlan(
            lesson_count=len(rows),
            threshold=self.threshold,
            due=len(rows) >= self.threshold,
            stale=self.stale_lessons(rows),
            clusters=self.clusters(rows),
        )


@dataclass(frozen=True)
class PrincipleEntry:
    """One numbered entry of devkit/docs/principles.md."""

    number: int
    text: str
    consumed_by: tuple[str, ...]
    class_key: str | None = None

    @classmethod
    def parse(cls, line: str, number: int | None = None) -> "PrincipleEntry | None":
        match = ENTRY_RE.match(line)
        if not match:
            return None
        body = match.group(2).strip()
        marker = CONSUMED_BY_RE.search(body)
        if marker:
            principle_part = body[:marker.start()].strip()
            anchors = tuple(
                anchor.strip()
                for anchor in body[marker.end():].split(",")
                if anchor.strip())
        else:
            principle_part, anchors = body, ()
        class_key = None
        tag = CLASS_TAG_RE.search(principle_part)
        if tag:
            class_key = tag.group(1)
            principle_part = principle_part[:tag.start()].strip()
        return cls(
            number=number if number is not None else int(match.group(1)),
            text=principle_part,
            consumed_by=anchors,
            class_key=class_key,
        )

    def with_number(self, number: int) -> "PrincipleEntry":
        return replace(self, number=number)

    def is_consumed(self, repo_root: Path) -> bool:
        root = Path(repo_root).resolve()
        for anchor in self.consumed_by:
            if anchor.strip().lower() in PENDING_ANCHORS:
                continue
            reference = anchor.split("#", 1)[0].strip()
            if not reference or Path(reference).is_absolute():
                continue
            candidate = (root / reference).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.is_file():
                return True
        return False

    def render(self) -> str:
        line = f"{self.number}. {self.text}"
        if self.class_key:
            line += f" [class: {self.class_key}]"
        if self.consumed_by:
            line += f" — consumed-by: {', '.join(self.consumed_by)}"
        return line


class PrinciplesDoc:
    """Reader/writer over the curated in-repo principles document."""

    def __init__(self, path: Path, repo_root: Path = REPO_ROOT):
        self.path = Path(path)
        self.repo_root = Path(repo_root)

    def read_text(self) -> str | None:
        try:
            return self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            raise UnverifiableError(
                f"principles doc unreadable: {self.path}: {exc}") from exc

    def entries(self) -> tuple[PrincipleEntry, ...]:
        text = self.read_text()
        if text is None:
            return ()
        found: list[PrincipleEntry] = []
        for line in text.split("\n"):
            entry = PrincipleEntry.parse(line)
            if entry is not None:
                found.append(entry)
        return tuple(found)

    def dropped_classes(self) -> tuple[str, ...]:
        text = self.read_text()
        if text is None:
            return ()
        keys: list[str] = []
        for line in text.split("\n"):
            match = DROPPED_CLASSES_RE.match(line)
            if match:
                keys.extend(key.strip()
                            for key in match.group(1).split(",")
                            if key.strip())
        return tuple(keys)

    def render(self, entries: Sequence[PrincipleEntry],
               dropped_classes: Sequence[str] = ()) -> str:
        lines = [PRINCIPLES_HEADER.rstrip("\n"), ""]
        if entries:
            lines.extend(entry.with_number(number).render()
                         for number, entry in enumerate(entries, start=1))
        else:
            lines.append(PRINCIPLES_EMPTY)
        dropped = sorted(dict.fromkeys(dropped_classes))
        if dropped:
            lines.append("")
            lines.append(f"<!-- dropped-classes: {', '.join(dropped)} -->")
        return "\n".join(lines) + "\n"

    def write(self, entries: Sequence[PrincipleEntry],
              dropped_classes: Sequence[str] = ()) -> None:
        AtomicWriter.write(self.path,
                           self.render(entries, dropped_classes))


class ProposalRenderer:
    """Deterministic proposal document for repeated classes."""

    @staticmethod
    def render_class(cluster: LessonCluster) -> str:
        if cluster.proposal_kind == "gate":
            heading = f"## GATE/PIN CARD — {cluster.key}"
        elif cluster.proposal_kind == "principle":
            heading = f"## NAMED PRINCIPLE — {cluster.key}"
        else:
            heading = ("## NORM LINE — "
                       "devkit/docs/development-standard.md")
        lines = [
            heading,
            f"class: {cluster.key}",
            f"lessons: {cluster.size} (kind={cluster.dominant_kind}, "
            f"source={cluster.dominant_source})",
            f"keywords: {', '.join(cluster.keywords) or '-'}",
            f"representative: {cluster.representative}",
        ]
        if cluster.proposal_kind == "gate":
            lines.append(
                f"proposed check: gate/pin the repeated class: "
                f"{cluster.representative}")
        elif cluster.proposal_kind == "principle":
            lines.append(f"proposed principle: {cluster.representative}")
        else:
            lines.append(
                f"proposed norm line: - {cluster.representative} "
                f"(repeated class: {cluster.key}; {cluster.size} lessons)")
        lines.append(_PROPOSAL_ACTIONS[cluster.proposal_kind])
        lines.append("evidence:")
        for lesson in cluster.members:
            lines.append(
                f"  - {lesson.ts} [{lesson.kind}/{lesson.source}] "
                f"{lesson.text} ({lesson.pipeline} #{lesson.issue})")
        return "\n".join(lines)

    @staticmethod
    def render(plan: DistillPlan) -> str:
        lines = [
            f"# Distill proposals — {SCHEMA}",
            "",
            f"lessons: {plan.lesson_count}  threshold: {plan.threshold}  "
            f"stale_pruned: {len(plan.stale)}  "
            f"repeated_classes: {len(plan.clusters)}",
            "",
        ]
        if not plan.clusters:
            lines.append("(no repeated class above min_count)")
        else:
            for cluster in plan.clusters:
                lines.append(ProposalRenderer.render_class(cluster))
                lines.append("")
        return "\n".join(lines).rstrip("\n") + "\n"


@dataclass(frozen=True)
class DistillOutcome:
    """What one mechanical distill pass did."""

    plan: DistillPlan
    kept: int
    pruned: int
    principles_kept: int
    principles_dropped: int
    principles_added: int
    proposals: str

    def summary(self) -> str:
        return (
            f"PRUNED {self.pruned}  KEPT {self.kept}  "
            f"CLUSTERS {len(self.plan.clusters)}  "
            f"PRINCIPLES kept={self.principles_kept} "
            f"dropped={self.principles_dropped} "
            f"added={self.principles_added}")


class DistillPass:
    """One mechanical distill pass over a due ledger."""

    def __init__(self, distiller: LessonsDistiller, principles_path: Path, *,
                 repo_root: Path = REPO_ROOT):
        self.distiller = distiller
        self.principles_path = Path(principles_path)
        self.repo_root = Path(repo_root)

    def run(self, proposals_path: Path | None = None) -> DistillOutcome:
        rows = self.distiller.read()
        plan = self.distiller.plan(rows)
        if not plan.due:
            raise RecordRefusedError(
                f"below threshold: {plan.lesson_count} lesson(s) < "
                f"{plan.threshold} — no distill due")
        stale_indexes = set(self.distiller.stale_indexes(rows))
        kept_rows = [row for index, row in enumerate(rows)
                     if index not in stale_indexes]
        kept_entries, dropped_entries, added_entries, suppressed = (
            self._update_principles(plan))
        proposals = ProposalRenderer.render(plan)
        if proposals_path is not None:
            AtomicWriter.write(Path(proposals_path), proposals)
        doc = PrinciplesDoc(self.principles_path, self.repo_root)
        doc.write([*kept_entries, *added_entries], suppressed)
        if stale_indexes:
            self.distiller.ledger.replace(kept_rows)
        return DistillOutcome(
            plan=plan,
            kept=len(kept_rows),
            pruned=len(stale_indexes),
            principles_kept=len(kept_entries),
            principles_dropped=len(dropped_entries),
            principles_added=len(added_entries),
            proposals=proposals,
        )

    def _update_principles(self, plan: DistillPlan):
        doc = PrinciplesDoc(self.principles_path, self.repo_root)
        existing = doc.entries()
        kept = [entry for entry in existing
                if entry.is_consumed(self.repo_root)]
        dropped = [entry for entry in existing
                   if not entry.is_consumed(self.repo_root)]
        known_keys = {entry.class_key for entry in kept
                      if entry.class_key}
        known_keys |= {LessonClusterer.text_key(entry.text)
                       for entry in kept}
        principle_keys: set[str] = set()
        for cluster in plan.clusters:
            if cluster.proposal_kind == "principle":
                principle_keys.add(cluster.key)
                principle_keys.add(
                    LessonClusterer.text_key(cluster.representative))
        suppressed = set(doc.dropped_classes())
        for entry in dropped:
            suppressed.add(entry.class_key
                           or LessonClusterer.text_key(entry.text))
        active_suppression = suppressed & principle_keys
        added: list[PrincipleEntry] = []
        for cluster in plan.clusters:
            if cluster.proposal_kind != "principle":
                continue
            cluster_keys = {cluster.key,
                            LessonClusterer.text_key(cluster.representative)}
            if (cluster_keys & known_keys
                    or cluster_keys & active_suppression):
                continue
            added.append(PrincipleEntry(
                number=0,
                text=cluster.representative,
                consumed_by=("pending",),
                class_key=cluster.key,
            ))
        return kept, dropped, added, sorted(active_suppression)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {text!r}")
    return value


def _at_least_two(text: str) -> int:
    value = int(text)
    if value < 2:
        raise argparse.ArgumentTypeError(f"must be >= 2, got {text!r}")
    return value


def _non_negative_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {text!r}")
    return value


def _aware_ts(text: str) -> str:
    if parse_ts(text) is None:
        raise argparse.ArgumentTypeError(
            f"must be a timezone-qualified ISO8601 timestamp, got {text!r}")
    return text


class LessonsDistillCli:
    """argparse front end for the lessons distill pass."""

    @staticmethod
    def _add_common(parser: argparse.ArgumentParser, *, primary: bool) -> None:
        parser.add_argument(
            "--ledger",
            default=None if primary else argparse.SUPPRESS,
            help="lessons ledger path override "
                 "(env KUNGLAO_LESSONS_LEDGER)")
        parser.add_argument(
            "--threshold", type=_positive_int,
            default=DEFAULT_THRESHOLD if primary else argparse.SUPPRESS,
            help=f"lessons needed before a distill pass is due "
                 f"(default {DEFAULT_THRESHOLD})")
        parser.add_argument(
            "--stale-days", type=_non_negative_int,
            default=DEFAULT_STALE_DAYS if primary else argparse.SUPPRESS,
            help=f"entries older than this many days are stale "
                 f"(default {DEFAULT_STALE_DAYS})")
        parser.add_argument(
            "--min-count", type=_at_least_two,
            default=DEFAULT_MIN_COUNT if primary else argparse.SUPPRESS,
            help=f"minimum lessons for a repeated class "
                 f"(default {DEFAULT_MIN_COUNT})")
        parser.add_argument(
            "--now", type=_aware_ts,
            default=None if primary else argparse.SUPPRESS,
            help="clock override (timezone-qualified ISO8601; tests)")

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="lessons_distill.py",
            description=(
                "Distill repeated lesson classes into principles "
                "(issue 1323). Exit: 0 pass / 1 REFUSE / 2 unverifiable "
                "/ 3 DUE (status: threshold reached)."))
        self._add_common(parser, primary=True)
        shared = argparse.ArgumentParser(add_help=False)
        self._add_common(shared, primary=False)
        sub = parser.add_subparsers(dest="action", required=True)
        sub.add_parser("status", parents=[shared],
                       help="threshold / class / stale summary (exit 3 DUE)")
        sub.add_parser("candidates", parents=[shared],
                       help="deterministic JSON digest (no writes)")
        run = sub.add_parser("pass", parents=[shared],
                             help="prune stale entries, update principles, "
                                  "render proposals")
        run.add_argument("--principles", default=None,
                         help="principles doc path override "
                              f"(default {PRINCIPLES_REL})")
        run.add_argument("--proposals", default=None,
                         help="write the proposal document to this path "
                              "(default: stdout)")
        run.add_argument("--repo-root", default=None,
                         help="repository root for consumed-by anchor "
                              "resolution (default: this checkout)")
        return parser

    def run(self, argv: list[str] | None = None) -> int:
        args = self.build_parser().parse_args(argv)
        handler = getattr(self, "_cmd_" + args.action)
        try:
            return handler(args)
        except UnverifiableError as exc:
            print(f"lessons_distill: {exc}", file=sys.stderr)
            return RC_UNVERIFIABLE
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            return RC_REFUSE

    @staticmethod
    def _build_distiller(args: argparse.Namespace) -> LessonsDistiller:
        ledger = LessonsLog(LessonsLog.resolve_path(args.ledger))
        now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) \
            if args.now else None
        return LessonsDistiller(
            ledger,
            threshold=args.threshold,
            stale_days=args.stale_days,
            min_count=args.min_count,
            now=now,
        )

    def _cmd_status(self, args: argparse.Namespace) -> int:
        plan = self._build_distiller(args).plan()
        print(f"lessons: {plan.lesson_count}  threshold: {plan.threshold}  "
              f"due: {'yes' if plan.due else 'no'}  "
              f"repeated_classes: {len(plan.clusters)}  "
              f"stale: {len(plan.stale)}")
        return RC_DUE if plan.due else RC_PASS

    def _cmd_candidates(self, args: argparse.Namespace) -> int:
        plan = self._build_distiller(args).plan()
        print(json.dumps(plan.to_dict(), sort_keys=True, indent=2,
                         ensure_ascii=False))
        return RC_PASS

    def _cmd_pass(self, args: argparse.Namespace) -> int:
        distiller = self._build_distiller(args)
        principles = (Path(args.principles).expanduser()
                      if args.principles
                      else REPO_ROOT / PRINCIPLES_REL)
        repo_root = (Path(args.repo_root).expanduser()
                     if args.repo_root else REPO_ROOT)
        proposals_path = (Path(args.proposals).expanduser()
                          if args.proposals else None)
        outcome = DistillPass(
            distiller, principles, repo_root=repo_root,
        ).run(proposals_path)
        print(outcome.summary())
        if proposals_path is None:
            print(outcome.proposals, end="")
        else:
            print(f"PROPOSALS {proposals_path}")
        return RC_PASS


def main(argv: list[str] | None = None) -> int:
    return LessonsDistillCli().run(argv)


if __name__ == "__main__":
    sys.exit(main())
