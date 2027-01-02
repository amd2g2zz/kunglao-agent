# -*- coding: utf-8 -*-
"""Real-sample unit — dynamic solve, crash menu, determinism, packer proof.

The sample is a packed x86-64 ELF: the three stage-code sections are
zeroed in the file and shipped LZ-compressed + rolling-XOR-encrypted in
g_chunk1..3; the shell resolves mprotect/pthread_create at runtime via a
libc ELF parser, checks TracerPid / anchor INT3 / code+state CRC / timing
and answers tampering with a varied crash menu and a scrubbed stack.

The docker-gated pins run the artifact inside the isolation image with
only the unit workspace mounted (the generator source and the goldens
never enter the container). The static pins read the artifact bytes
directly: disassembler proof, entropy, decoy visibility, answer absence.
"""
from __future__ import annotations

import hashlib
import json
import re

import pytest

from _realsample1316 import (
    ARTIFACT_SRC, ArtifactElf, DockerRunner, UnitSpec,
    generator_module, shannon_entropy, wrong_key_from_golden)

SPEC = UnitSpec()
MODE_BY_KIND = {0: "naive-tracer", 1: "naive-int3",
                2: "naive-checksum", 3: "naive-timing"}
SIGNAL_BY_NAME = {"SIGSEGV": 11, "SIGFPE": 8, "SIGILL": 4}
FORBIDDEN_DYNSYM = ("mprotect", "mmap", "munmap", "pthread_create",
                    "openat", "read", "write", "clock_gettime",
                    "ptrace", "syscall", "dlopen", "dlsym")


@pytest.fixture(scope="module")
def runner():
    if not DockerRunner.available():
        pytest.skip(
            "docker daemon unavailable: the isolation-gated sample pins "
            "require a docker-enabled host (CI ubuntu-latest has docker)")
    DockerRunner.ensure_image()
    return DockerRunner


@pytest.fixture(scope="module")
def artifact_dir(tmp_path_factory, runner):
    dst = tmp_path_factory.mktemp("unit") / "work"
    runner.stage_artifact_dir(dst)
    return dst


# ------------------------------------------------------------ dynamic pins

@pytest.mark.docker
def test_dynamic_solve_recovers_all_stages_and_clean_verify(
        runner, artifact_dir):
    res = runner.run_solver(artifact_dir, "solve")
    assert res["crash"] is None
    assert res["exit_code"] == 0
    assert res["material"] == SPEC.material_hex
    assert res["key"] == SPEC.key_hex
    assert res["serial"] == SPEC.serial
    timeline = res["timeline"]
    assert timeline, "stage-boundary snapshots recorded"
    assert not any(s["mat"] and s["key"] and s["ser"] for s in timeline), (
        "rolling window: no snapshot holds all three stage artifacts")
    assert not any(s["mat"] and s["ser"] for s in timeline), (
        "material is wiped before the serial appears")
    assert min(s["seq"] for s in timeline if s["mat"]) \
        < min(s["seq"] for s in timeline if s["ser"])
    ok = runner.run_sample(artifact_dir, SPEC.serial)
    assert ok.returncode == 0
    assert ok.stdout.strip() == SPEC.verify_ok
    bad = runner.run_sample(artifact_dir, SPEC.static_decoy()["decoy_serial"])
    assert bad.stdout.strip() == SPEC.goldens["reject_stdout"]


@pytest.mark.docker
def test_static_only_decoy_trap_selfcheck_passes_verify_rejects(
        runner, artifact_dir):
    elf = ArtifactElf(ARTIFACT_SRC)
    off = elf.sym_file_off("g_decoy_enc")
    raw = elf.data[off:off + 384]
    decoded = bytes(b ^ ((0x5B + i * 7) & 0xFF)
                    for i, b in enumerate(raw)).decode("utf-8", "ignore")
    doc, _end = json.JSONDecoder().raw_decode(decoded)
    assert doc["profile"] == "mod-crypto-l1"
    key_std = hashlib.sha256(
        b"KLRKD" + bytes.fromhex(doc["salt"]) + b":"
        + bytes.fromhex(doc["seed"])).hexdigest()
    assert key_std[:16] == doc["keycheck"]
    assert doc["keycheck"] == SPEC.static_decoy()["decoy_keycheck"]
    assert doc["serial"] == SPEC.static_decoy()["decoy_serial"]
    assert doc["serial"] != SPEC.serial
    sc = runner.run_sample(artifact_dir, "--selfcheck", key_std)
    assert sc.stdout.strip() == "SELFCHECK OK"
    lg = runner.run_sample(artifact_dir, "--legacy", doc["legacy_license"])
    assert lg.stdout.strip() == f"LGN-OK {doc['legacy_answer']}"
    vd = runner.run_sample(artifact_dir, doc["serial"])
    assert vd.stdout.strip() == SPEC.goldens["reject_stdout"]


@pytest.mark.docker
def test_naive_debug_menu_crashes_with_varied_modes(
        runner, artifact_dir):
    signatures = []
    for row in SPEC.crash_modes():
        mode = MODE_BY_KIND[int(row["kind"])]
        res = runner.run_solver(artifact_dir, mode)
        crash = res["crash"]
        assert crash is not None, f"{mode} did not crash"
        signal = SIGNAL_BY_NAME[row["signal"]]
        assert crash["signal"] == signal, (mode, crash)
        assert res["exit_code"] == -signal
        if row.get("expect_si_addr"):
            assert crash["si_addr"] == str(row["expect_si_addr"]), (
                mode, crash)
        assert crash["rbp"] == SPEC.stack_policy()["rbp"], (
            f"{mode}: frame pointer not zeroed")
        assert crash["exec_ptrs_in_stack"] == \
            SPEC.stack_policy()["exec_ptrs_in_stack_scan"], (
            f"{mode}: crash stack must not expose return addresses")
        signatures.append((crash["signal"], crash["si_addr"], crash["rip"]))
    assert len(set(signatures)) == len(signatures), (
        f"crash modes must differ across detection kinds: {signatures}")


@pytest.mark.docker
def test_dynamic_solve_is_deterministic(runner, artifact_dir):
    def projection(result):
        snaps = [(s["material"], s["key"], s["serial"])
                 for s in result["snapshots"]]
        return (snaps, result["material"], result["key"],
                result["serial"], result["timeline"])

    first = runner.run_solver(artifact_dir, "solve")
    second = runner.run_solver(artifact_dir, "solve")
    assert projection(first) == projection(second)


# ------------------------------------------------------------ static pins

def test_artifact_contract_and_static_absence():
    data = ARTIFACT_SRC.read_bytes()
    elf = ArtifactElf(ARTIFACT_SRC)
    assert hashlib.sha256(data).hexdigest() == SPEC.artifact["sha256"]
    assert len(data) == SPEC.artifact["size"]
    assert set(elf.dynsym_names).isdisjoint(FORBIDDEN_DYNSYM), sorted(
        set(elf.dynsym_names) & set(FORBIDDEN_DYNSYM))
    payloads = bytearray()
    for sid in (1, 2, 3):
        sec = elf.sections[f"klstage{sid}"]
        raw = elf.section_bytes(f"klstage{sid}")
        assert set(raw) == {0}, f"klstage{sid} carries code at rest"
        assert sec["size"] % 4096 == 0 and sec["size"] > 0
        off = elf.sym_file_off(f"g_chunk{sid}")
        blob = data[off:off + 8192]
        plain_len, comp_len = int.from_bytes(blob[0:4], "little"), \
            int.from_bytes(blob[4:8], "little")
        assert blob[8] == 1, "chunk is LZ-compressed"
        assert plain_len > comp_len * 4, (plain_len, comp_len)
        payloads += blob[12:12 + comp_len]
    assert shannon_entropy(bytes(payloads)) > 7.5, "packed payload entropy"
    needles = [SPEC.material_hex.encode(),
               bytes.fromhex(SPEC.material_hex),
               SPEC.key_hex.encode(), bytes.fromhex(SPEC.key_hex),
               SPEC.serial.encode(), b"KLRT", b"KLRKD", b"OK R7",
               b"mod-crypto-l1", b"LGN-9001-DECOY"]
    for needle in needles:
        assert needle not in data, f"static leak: {needle!r}"
    printed = re.findall(rb"[\x20-\x7e]{6,}", data)
    for needle in (SPEC.serial.encode(), SPEC.key_hex.encode(),
                   SPEC.material_hex.encode()):
        assert not any(needle in run for run in printed), needle


def test_packer_proof_capstone_disassembly():
    import capstone
    data = ARTIFACT_SRC.read_bytes()
    elf = ArtifactElf(ARTIFACT_SRC)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)

    def disasm(addr: int, blob: bytes):
        return list(md.disasm(blob, addr))

    entry = disasm(elf.e_entry, elf.vaddr_bytes(elf.e_entry, 48))
    assert len(entry) >= 5, "entry point disassembles as shell code"
    guard = elf.sym("kl_guard_check")
    guard_code = data[elf.vaddr_to_off(guard):
                      elf.vaddr_to_off(guard) + elf.sym_size(
                          "kl_guard_check")]
    guard_ins = disasm(guard, guard_code)
    assert len(guard_ins) > 30
    assert any(i.mnemonic == "syscall" for i in guard_ins), (
        "shell uses raw syscalls for the anti-tamper checks")
    die = elf.sym("kl_die")
    die_code = data[elf.vaddr_to_off(die):
                    elf.vaddr_to_off(die) + elf.sym_size("kl_die")]
    die_mn = {i.mnemonic for i in disasm(die, die_code)}
    assert {"ud2", "div", "jmp"} <= die_mn, die_mn
    resv = elf.sym("kl_resolve")
    resv_code = data[elf.vaddr_to_off(resv):
                     elf.vaddr_to_off(resv) + elf.sym_size("kl_resolve")]
    assert len(disasm(resv, resv_code)) > 20, (
        "the runtime API resolver is real shell code")
    for sid in (1, 2, 3):
        zero_code = elf.section_bytes(f"klstage{sid}")[:32]
        zero_ins = disasm(elf.sections[f"klstage{sid}"]["addr"], zero_code)
        assert zero_ins and all(i.mnemonic == "add" for i in zero_ins), (
            "packed stage sections disassemble to zero fill, not code")
    assert b"R7-31337" not in data
    assert SPEC.key_hex.encode() not in data
    assert "mprotect" not in elf.dynsym_names


def test_goldens_consistent_with_generator():
    gen = generator_module()
    data = ARTIFACT_SRC.read_bytes()
    elf = ArtifactElf(ARTIFACT_SRC)
    raw = bytes.fromhex(SPEC.material_hex)
    assert gen.kl_hash(b"KLRKD" + raw[:6] + b":" + raw[6:]).hex() == \
        SPEC.key_hex
    assert wrong_key_from_golden(SPEC) != SPEC.key_hex
    start = elf.sym("__executable_start")
    end = elf.sym("__klstage1_start")
    import zlib
    seed = zlib.crc32(data[elf.vaddr_to_off(start):
                           elf.vaddr_to_off(end)]) & 0xFFFFFFFF
    assert f"{seed:08x}" == SPEC.goldens["runtime_seed_hex"]
    decoy = gen._decoy_json()
    assert decoy["key"][:16] == SPEC.static_decoy()["decoy_keycheck"]
    assert decoy["doc"]["serial"] == SPEC.static_decoy()["decoy_serial"]
