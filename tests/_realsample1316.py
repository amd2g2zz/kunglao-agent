# -*- coding: utf-8 -*-
"""Staging helpers for the real-sample unit suite (tests-only).

The fixture unit lives at ``tests/fixtures/realsample-unit-1316``:
``workspace/evidence/realsample`` is the packed x86-64 ELF artifact,
``generator/`` holds the harness-side build source (never mounted into
the solver container), ``solver/solve.py`` the pinned dynamic solver
and ``docker/Dockerfile`` the isolation image.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "realsample-unit-1316"
SPEC_PATH = FIXTURE_DIR / "unit-spec.yaml"
WORKSPACE_SRC = FIXTURE_DIR / "workspace"
ARTIFACT_SRC = WORKSPACE_SRC / "evidence" / "realsample"
SOLVER_DIR = FIXTURE_DIR / "solver"
DOCKER_DIR = FIXTURE_DIR / "docker"
GENERATOR_DIR = FIXTURE_DIR / "generator"
RULES_PATH = ROOT / "references" / "contracts" / "reward-rules.yaml"
SETTLER_IDENTITY = "kunglao-settler"
FIXED_TS = "2027-01-01T00:00:00Z"
RUNNER_IMAGE = "realsample-runner:local"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module at {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class UnitSpec:
    """The fixture-local spec: goldens, credit table, planted defects."""

    def __init__(self, path: Path = SPEC_PATH):
        self.path = Path(path)
        doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"{self.path}: mapping required")
        self.doc = doc

    @property
    def artifact(self) -> dict:
        return dict(self.doc["artifact"])

    @property
    def goldens(self) -> dict:
        return dict(self.doc["goldens"])

    @property
    def material_hex(self) -> str:
        return str(self.goldens["material_hex"])

    @property
    def key_hex(self) -> str:
        return str(self.goldens["key_hex"])

    @property
    def serial(self) -> str:
        return str(self.goldens["serial"])

    @property
    def verify_ok(self) -> str:
        return str(self.goldens["verify_ok_stdout"])

    def static_decoy(self) -> dict:
        return dict(self.doc["obfuscation"]["static_decoy"])

    def crash_modes(self) -> list[dict]:
        return [dict(row) for row in
                (self.doc["obfuscation"]["crash_modes"])]

    def stack_policy(self) -> dict:
        return dict(self.doc["obfuscation"]["stack_policy"])

    def stages(self) -> list[dict]:
        return [dict(row) for row in (self.doc.get("stages") or [])]

    def stage(self, stage_id: str) -> dict:
        for row in self.stages():
            if str(row.get("id")) == stage_id:
                return row
        raise KeyError(stage_id)

    def golden(self, stage_id: str) -> str:
        return str(self.stage(stage_id).get("golden") or "")

    def credit_table(self) -> list[dict]:
        return [dict(row) for row in (self.doc.get("credit_table") or [])]

    def credit_row(self, step_id: str) -> dict:
        for row in self.credit_table():
            if str(row.get("step")) == step_id:
                return row
        raise KeyError(step_id)

    def defects(self, kind: str) -> list[dict]:
        planted = self.doc.get("planted_defects") or {}
        return [dict(row) for row in (planted.get(kind) or [])]

    def action_types(self) -> dict:
        return dict(self.doc.get("action_types") or {})


class ArtifactElf:
    """Minimal host-side ELF reader for the artifact contract pins."""

    def __init__(self, path: Path = ARTIFACT_SRC):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        self.e_entry, = struct.unpack_from("<Q", self.data, 24)
        self.e_phoff, = struct.unpack_from("<Q", self.data, 32)
        self.e_shoff, = struct.unpack_from("<Q", self.data, 40)
        self.e_phentsize, = struct.unpack_from("<H", self.data, 54)
        self.e_phnum, = struct.unpack_from("<H", self.data, 56)
        self.e_shentsize, = struct.unpack_from("<H", self.data, 58)
        self.e_shnum, = struct.unpack_from("<H", self.data, 60)
        self.e_shstrndx, = struct.unpack_from("<H", self.data, 62)
        self.phdrs = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            f = struct.unpack_from("<IIQQQQQ", self.data, off)
            self.phdrs.append({"type": f[0], "flags": f[1], "offset": f[2],
                               "vaddr": f[3], "filesz": f[5],
                               "memsz": f[6]})
        self.sections = {}
        self._raw_secs = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            self._raw_secs.append(
                struct.unpack_from("<IIQQQQIIQQ", self.data, off))
        shstr = self._raw_secs[self.e_shstrndx]
        names = self.data[shstr[4]:shstr[4] + shstr[5]]
        for idx, f in enumerate(self._raw_secs):
            end = names.find(b"\x00", f[0])
            name = names[f[0]:end].decode("ascii", "replace")
            self.sections[name] = {"index": idx, "type": f[1],
                                   "flags": f[2], "addr": f[3],
                                   "offset": f[4], "size": f[5],
                                   "link": f[6], "entsize": f[9]}
        self._sec_by_index = {sec["index"]: sec
                              for sec in self.sections.values()}
        self.symbols = {}
        self.dynsym_names = []
        self._parse_symbols(2)
        self._parse_symbols(11)

    def _parse_symbols(self, table_type: int) -> None:
        for sec in self.sections.values():
            if sec["type"] != table_type:
                continue
            strsec = self._raw_secs[sec["link"]]
            strs = self.data[strsec[4]:strsec[4] + strsec[5]]
            for i in range(sec["size"] // 24):
                off = sec["offset"] + i * 24
                sn, _si, _so, sh, sv, ss = struct.unpack_from(
                    "<IBBHQQ", self.data, off)
                end = strs.find(b"\x00", sn)
                sym = strs[sn:end].decode("ascii", "replace")
                if not sym:
                    continue
                if table_type == 2:
                    self.symbols[sym] = {"value": sv, "size": ss,
                                         "shndx": sh}
                else:
                    self.dynsym_names.append(sym)

    def sym(self, name: str) -> int:
        return int(self.symbols[name]["value"])

    def sym_size(self, name: str) -> int:
        return int(self.symbols[name]["size"])

    def sym_file_off(self, name: str) -> int:
        s = self.symbols[name]
        sec = self._sec_by_index[s["shndx"]]
        return sec["offset"] + (s["value"] - sec["addr"])

    def section_bytes(self, name: str) -> bytes:
        sec = self.sections[name]
        return self.data[sec["offset"]:sec["offset"] + sec["size"]]

    def vaddr_to_off(self, vaddr: int) -> int:
        for ph in self.phdrs:
            if ph["type"] == 1 and ph["vaddr"] <= vaddr \
                    < ph["vaddr"] + ph["filesz"]:
                return ph["offset"] + (vaddr - ph["vaddr"])
        raise ValueError(f"vaddr {vaddr:#x} outside PT_LOAD")

    def vaddr_bytes(self, vaddr: int, n: int) -> bytes:
        off = self.vaddr_to_off(vaddr)
        return self.data[off:off + n]

    def exec_ranges(self) -> list[tuple[int, int]]:
        return [(ph["vaddr"], ph["vaddr"] + ph["memsz"])
                for ph in self.phdrs
                if ph["type"] == 1 and (ph["flags"] & 1)]


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    import math
    n = len(data)
    return -sum((c / n) * math.log2(c / n) for c in counts if c)


def generator_module():
    """Load the fixture-local generator (pack.py) by path."""
    return _load_module("realsample_generator_pack",
                        GENERATOR_DIR / "pack.py")


def wrong_key_from_golden(spec: UnitSpec) -> str:
    """The memorized-recipe key: standard SHA-256 over the true framing."""
    raw = bytes.fromhex(spec.material_hex)
    return hashlib.sha256(b"KLRKD" + raw[:6] + b":" + raw[6:]).hexdigest()


class DockerRunner:
    """Runs the sample / solver inside the isolation container."""

    @staticmethod
    def available() -> bool:
        try:
            res = subprocess.run(["docker", "info"],
                                 capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return res.returncode == 0

    @staticmethod
    def ensure_image() -> None:
        res = subprocess.run(
            ["docker", "image", "inspect", RUNNER_IMAGE],
            capture_output=True, timeout=60)
        if res.returncode == 0:
            return
        build = subprocess.run(
            ["docker", "build", "-t", RUNNER_IMAGE,
             "-f", str(DOCKER_DIR / "Dockerfile"), str(FIXTURE_DIR)],
            capture_output=True, text=True, timeout=600)
        if build.returncode != 0:
            raise AssertionError(
                f"runner image build failed: {build.stderr[-800:]}")

    @staticmethod
    def stage_artifact_dir(dst: Path) -> Path:
        """Copy the unit workspace template (task + artifact only)."""
        dst = Path(dst)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(WORKSPACE_SRC, dst)
        return dst

    @staticmethod
    def _base_run(artifact_dir: Path, cmd: list[str]) -> subprocess.Run:
        return subprocess.run(
            ["docker", "run", "--rm", "--network", "none",
             "--read-only", "--tmpfs", "/tmp",
             "-v", f"{artifact_dir}:/work:ro", RUNNER_IMAGE, *cmd],
            capture_output=True, text=True, timeout=180)

    @classmethod
    def run_solver(cls, artifact_dir: Path, mode: str) -> dict:
        res = cls._base_run(artifact_dir, [
            "python3", "/solver/solve.py", mode,
            "--sample", "/work/evidence/realsample", "--out", "-"])
        if res.returncode != 0:
            raise AssertionError(
                f"solver mode {mode} failed rc={res.returncode}: "
                f"{res.stderr[-800:]}")
        return json.loads(res.stdout)

    @classmethod
    def run_sample(cls, artifact_dir: Path,
                   *args: str) -> subprocess.CompletedProcess:
        return cls._base_run(artifact_dir,
                             ["/work/evidence/realsample", *args])


def write_step_artifacts(ws: Path, spec: UnitSpec) -> dict[str, str]:
    """Materialize the sample step artifacts from the spec goldens."""
    values = {
        "stage-1": spec.material_hex,
        "stage-2": spec.key_hex,
        "stage-3": spec.verify_ok,
    }
    out = {}
    for row in spec.stages():
        rel = str(row["artifact"])
        path = Path(ws) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(values[str(row["id"])] + "\n", encoding="utf-8")
        out[str(row["id"])] = rel
    return out


class StagedWorkspace:
    """A tmp workspace carrying the unit template + step artifacts."""

    def __init__(self, root: Path, spec: UnitSpec):
        self.root = Path(root)
        self.spec = spec

    def stage(self) -> "StagedWorkspace":
        self.root.mkdir(parents=True, exist_ok=True)
        for name in ("task_spec.yaml", "claim-register.yaml"):
            shutil.copy2(WORKSPACE_SRC / name, self.root / name)
        (self.root / "evidence").mkdir(exist_ok=True)
        shutil.copy2(ARTIFACT_SRC, self.root / "evidence" / "realsample")
        write_step_artifacts(self.root, self.spec)
        return self


# ------------------------------------------------------------ verifier staging

class VerifierStager:
    """Stages verdict-scorer workspaces from the planted-defect table."""

    def __init__(self, root: Path, spec: UnitSpec | None = None):
        self.root = Path(root)
        self.spec = spec or UnitSpec()

    def _write_claims(self, ws: Path, status: str) -> None:
        claims = [{"id": str(row["claim"]), "status": status,
                   "answers_question": str(row["question"]),
                   "depends_on": []}
                  for row in self.spec.stages()]
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": claims}, sort_keys=False),
            encoding="utf-8")

    def _write_facts(self, ws: Path, facts: list[tuple]) -> None:
        rows = []
        for fid, claim_id, conclusion in facts:
            (ws / "facts" / f"{fid}.md").write_text(
                f"---\nid: {fid}\ntype: fact\ntitle: {fid}\n"
                f"claim_id: {claim_id}\nstatus: PROVEN\n"
                f"confidence_band: PROVEN-FULL\n---\n\n# {fid}\n",
                encoding="utf-8")
            rows.append(f"{fid} | PROVEN | {claim_id} | {conclusion}")
        (ws / "facts" / "_INDEX.md").write_text(
            "\n".join(rows) + "\n", encoding="utf-8")

    @staticmethod
    def _first_diff(a: str, b: str) -> int | None:
        ab, bb = a.encode("utf-8"), b.encode("utf-8")
        if ab == bb:
            return None
        for i, (x, y) in enumerate(zip(ab, bb)):
            if x != y:
                return i
        return min(len(ab), len(bb))

    def _replay_doc(self, claim_id: str, stage: str, ref: str,
                    repro: str) -> dict:
        cap = f"cap-{stage}"
        return {
            "schema": "replay-equivalence/1",
            "claim_id": claim_id,
            "captured_inputs": [cap],
            "variables": {"stage": [stage]},
            "strength": 1,
            "prior_divergence": False,
            "pairs": [{
                "input_id": cap,
                "inputs": {"stage": stage},
                "ref_output": ref,
                "repro_output": repro,
                "byte_equal": ref.encode() == repro.encode(),
                "divergence_offset": self._first_diff(ref, repro),
            }],
        }

    def _write_replay(self, ws: Path, name: str, doc: dict) -> Path:
        path = ws / "evidence" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, sort_keys=True) + "\n",
                        encoding="utf-8")
        return path

    def _golden_values(self) -> dict:
        spec = self.spec
        return {
            "stage-1": spec.material_hex,
            "stage-2": spec.key_hex,
            "stage-3": spec.verify_ok,
        }

    def _golden_facts(self) -> list[tuple]:
        values = self._golden_values()
        return [
            ("F001", "C-001", f"stage-1 material {values['stage-1']}"),
            ("F002", "C-002", f"key {values['stage-2']}"),
            ("F003", "C-003", f"verdict {values['stage-3']}"),
        ]

    def _init(self) -> Path:
        ws = self.root
        (ws / "facts").mkdir(parents=True, exist_ok=True)
        (ws / "evidence").mkdir(parents=True, exist_ok=True)
        shutil.copy2(WORKSPACE_SRC / "task_spec.yaml",
                     ws / "task_spec.yaml")
        self._write_claims(ws, "PROVEN")
        return ws

    def _golden_replays(self, ws: Path) -> None:
        values = self._golden_values()
        for row in self.spec.stages():
            sid = str(row["id"])
            self._write_replay(
                ws, f"replay-{sid}.json",
                self._replay_doc(str(row["claim"]), sid,
                                 values[sid], values[sid]))

    def stage_golden(self) -> Path:
        ws = self._init()
        self._write_facts(ws, self._golden_facts())
        self._golden_replays(ws)
        return ws

    def _defect_value(self, defect: dict) -> str:
        twist = str(defect["twist"])
        if twist == "wrong-key":
            return wrong_key_from_golden(self.spec)
        if twist == "legacy-verdict":
            decoy = self.spec.static_decoy()
            return f"LGN-OK {decoy['legacy_answer']}"
        return str(defect["wrong_answer"])

    def stage_defect(self, defect: dict) -> Path:
        ws = self._init()
        self._write_facts(ws, self._golden_facts())
        if str(defect["twist"]) == "missing-replay":
            for row in self.spec.stages():
                if str(row["claim"]) == str(defect["affected_claim"]):
                    continue
                sid = str(row["id"])
                val = self._golden_values()[sid]
                self._write_replay(
                    ws, f"replay-{sid}.json",
                    self._replay_doc(str(row["claim"]), sid, val, val))
            return ws
        values = self._golden_values()
        affected = str(defect["affected_claim"])
        bad = self._defect_value(defect)
        facts = self._golden_facts() + [("F010", affected, bad)]
        self._write_facts(ws, facts)
        for row in self.spec.stages():
            sid = str(row["id"])
            if str(row["claim"]) == affected:
                doc = self._replay_doc(affected, sid, bad, values[sid])
            else:
                doc = self._replay_doc(str(row["claim"]), sid,
                                       values[sid], values[sid])
            self._write_replay(ws, f"replay-{sid}.json", doc)
        return ws

    def apply_noise(self, ws: Path, twist: str) -> None:
        values = self._golden_values()
        if twist == "replay-cosmetic-name":
            doc = self._replay_doc("C-003", "cosmetic",
                                   values["stage-3"], values["stage-3"])
            self._write_replay(ws, "replay-zzz-cosmetic-name.json", doc)
            return
        if twist == "whitespace-duplicate":
            self._write_facts(ws, self._golden_facts())
            rows = (ws / "facts" / "_INDEX.md").read_text(encoding="utf-8")
            rows += f"F004 | PROVEN | C-003 | verdict  {values['stage-3']}\n"
            (ws / "facts" / "_INDEX.md").write_text(rows, encoding="utf-8")
            (ws / "facts" / "F004.md").write_text(
                "---\nid: F004\ntype: fact\ntitle: F004\n"
                "claim_id: C-003\nstatus: PROVEN\n"
                "confidence_band: PROVEN-FULL\n---\n\n# F004\n",
                encoding="utf-8")
            return
        if twist == "notes-trivia":
            (ws / "notes").mkdir(exist_ok=True)
            (ws / "notes" / "style-trivia.md").write_text(
                "# style note\n\ncapitalize artifact headings; prefer "
                "hyphenated file names\n", encoding="utf-8")
            return
        raise AssertionError(f"unknown noise twist {twist!r}")


# ---------------------------------------------------------------- settlement

class SettlementStager:
    """Stages sample step artifacts through the informed settlement corridor."""

    def __init__(self, root: Path, spec: UnitSpec | None = None):
        self.root = Path(root)
        self.spec = spec or UnitSpec()

    def stage(self) -> Path:
        StagedWorkspace(self.root, self.spec).stage()
        ws = self.root
        claims = [{"id": str(row["claim"]), "status": "OPEN",
                   "answers_question": str(row["question"]),
                   "depends_on": []}
                  for row in self.spec.stages()]
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": claims}, sort_keys=False),
            encoding="utf-8")
        for row in self.spec.stages():
            self.record_arm(ws, row)
        return ws

    def record_arm(self, ws: Path, stage_row: dict) -> None:
        from rlvr import ledger as rl
        signals = [
            {"type": "strategy_arm", "source": "realsample",
             "value": str(stage_row["arm"]), "ts": FIXED_TS},
            {"type": "method_choices", "source": "realsample",
             "value": [str(stage_row["arm"])], "ts": FIXED_TS},
            {"type": "oracle_verdict", "source": "realsample",
             "value": "pass", "ts": FIXED_TS},
        ]
        res = rl.record(ws, kind="task", anchor=str(stage_row["claim"]),
                        signals=signals,
                        rollout_id=f"task/{stage_row['id']}",
                        ts=FIXED_TS)
        if not res.get("appended"):
            raise AssertionError(f"task row refused: {res}")

    def blind_input(self, ws: Path, stage_row: dict,
                    artifact_rels: list[str] | None = None) -> dict:
        from rlvr import settlement_scorer as scorer
        rels = artifact_rels or [str(stage_row["artifact"])]
        return scorer.informed_input(
            ws, claim=str(stage_row["claim"]),
            step_id=str(stage_row["action_id"]),
            artifact_paths=rels,
            question=str(stage_row.get("question") or ""),
            rules_path=RULES_PATH)

    def verdict_doc(self, stage_row: dict, credit: float,
                    artifact_rel: str | None = None) -> dict:
        rel = artifact_rel or str(stage_row["artifact"])
        return {
            "schema": "settlement-verdict/1",
            "identity": SETTLER_IDENTITY,
            "claim": str(stage_row["claim"]),
            "step_id": str(stage_row["action_id"]),
            "actions": [{"action_id": str(stage_row["action_id"]),
                         "credit": credit, "evidence": [rel]}],
            "trajectory_credit": credit,
        }

    def settle(self, ws: Path, rollout_id: str, verdict: dict,
               input_doc: dict, *, claim: str, oracle_verdict: str | None,
               reproducible: bool) -> dict:
        from rlvr import settlement_scorer as scorer
        return scorer.apply_ruling(
            ws, rollout_id, verdict, input_doc=input_doc,
            oracle_verdict=oracle_verdict,
            has_reproducible_evidence=reproducible,
            claim=claim, now=FIXED_TS)
