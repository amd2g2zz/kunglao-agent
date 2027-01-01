#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""solve.py — pinned dynamic solver for the real-sample artifact.

Runs inside the solver container with only the artifact mounted. Two
families of modes:

  solve           dynamic solve: ptrace syscall tracing that neutralizes
                  the anti-tamper detection (fakes the TracerPid read,
                  synthesizes a monotonic clock for the timing check, uses
                  no software breakpoints and writes no code bytes), then
                  snapshots the stage output globals at every mprotect
                  boundary and recovers material -> key -> serial.
  naive-tracer    attach without neutralizing: the TracerPid check fires
                  (crash mode 0: SIGSEGV write to unmapped page).
  naive-int3      neutralized tracer + one 0xCC software breakpoint on an
                  anchored shell function: the INT3 sweep fires
                  (crash mode 1: SIGFPE division by zero).
  naive-checksum  neutralized tracer + one patched byte in the protected
                  state: the checksum fires (crash mode 2: SIGILL ud2).
  naive-timing    neutralized tracer + a +5s clock jump: the timing check
                  fires (crash mode 3: SIGSEGV wild jump).

Every crash record carries the signal, si_addr, rbp/rsp/rip and a scan
of the crash stack for pointers into executable memory (the protector
scrambles the stack before dying, so no clean backtrace is exposed).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import struct
import sys
from pathlib import Path

libc = ctypes.CDLL("libc.so.6", use_errno=True)
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p,
                        ctypes.c_void_p]
libc.ptrace.restype = ctypes.c_long

PTRACE_TRACEME = 0
PTRACE_PEEKDATA = 2
PTRACE_POKEDATA = 5
PTRACE_CONT = 7
PTRACE_GETREGS = 12
PTRACE_SYSCALL = 24
PTRACE_SETOPTIONS = 0x4200
PTRACE_GETEVENTMSG = 0x4201
PTRACE_GETSIGINFO = 0x4202

PTRACE_O_TRACESYSGOOD = 0x00000001
PTRACE_O_TRACECLONE = 0x00000008

__WALL = 0x40000000
SIGTRAP = 5
SIGSTOP = 19
SIGSEGV = 11
SIGILL = 4
SIGFPE = 8

SYS_read = 0
SYS_clock_gettime = 228
SYS_mprotect = 10
SYS_openat = 257

REG_NAMES = ("r15", "r14", "r13", "r12", "rbp", "rbx", "r11", "r10",
             "r9", "r8", "rax", "rcx", "rdx", "rsi", "rdi", "orig_rax",
             "rip", "cs", "eflags", "rsp", "ss", "fs_base", "gs_base",
             "ds", "es", "fs", "gs")


def _dbg(msg: str) -> None:
    if os.environ.get("KL_TRACE_DEBUG"):
        sys.stderr.write("[trace] " + msg + "\n")


def peek_word(pid: int, addr: int) -> int:
    ctypes.set_errno(0)
    libc.ptrace.restype = ctypes.c_long
    ret = libc.ptrace(PTRACE_PEEKDATA, pid, ctypes.c_void_p(addr),
                      ctypes.c_void_p(0))
    if ret == -1 and ctypes.get_errno() != 0:
        raise OSError(f"PEEKDATA {addr:#x}: errno={ctypes.get_errno()}")
    return ret & 0xFFFFFFFFFFFFFFFF


def peek(pid: int, addr: int, n: int) -> bytes:
    out = bytearray()
    off = 0
    while off < n:
        w = peek_word(pid, addr + off)
        chunk = struct.pack("<Q", w)
        take = min(8, n - off)
        out += chunk[:take]
        off += take
    return bytes(out)


def poke(pid: int, addr: int, data: bytes) -> None:
    off = 0
    while off < len(data):
        chunk = data[off:off + 8]
        if len(chunk) < 8:
            old = peek_word(pid, addr + off)
            cur = struct.pack("<Q", old)
            chunk = chunk + cur[len(chunk):]
        word = struct.unpack("<Q", chunk)[0]
        ctypes.set_errno(0)
        libc.ptrace.restype = ctypes.c_long
        ret = libc.ptrace(PTRACE_POKEDATA, pid, ctypes.c_void_p(addr + off),
                          ctypes.c_void_p(word))
        if ret == -1:
            raise OSError(f"POKEDATA {addr + off:#x}: "
                          f"errno={ctypes.get_errno()}")
        off += 8


def read_cstr(pid: int, addr: int, limit: int = 256) -> str:
    out = bytearray()
    while len(out) < limit:
        base = addr + len(out)
        w = peek_word(pid, base)
        chunk = struct.pack("<Q", w)
        for b in chunk:
            if b == 0:
                return out.decode("utf-8", "replace")
            out.append(b)
    return out.decode("utf-8", "replace")


def get_regs(pid: int) -> dict:
    buf = ctypes.create_string_buffer(27 * 8)
    ctypes.set_errno(0)
    ret = libc.ptrace(PTRACE_GETREGS, pid, ctypes.c_void_p(0), buf)
    if ret == -1:
        raise OSError(f"GETREGS: errno={ctypes.get_errno()}")
    vals = struct.unpack("<27Q", buf.raw)
    return dict(zip(REG_NAMES, vals))


def get_siginfo(pid: int) -> dict:
    buf = ctypes.create_string_buffer(128)
    ctypes.set_errno(0)
    ret = libc.ptrace(PTRACE_GETSIGINFO, pid, ctypes.c_void_p(0), buf)
    if ret == -1:
        return {}
    signo, errno, code = struct.unpack_from("<iii", buf.raw, 0)
    addr = struct.unpack_from("<Q", buf.raw, 16)[0]
    return {"si_signo": signo, "si_errno": errno, "si_code": code,
            "si_addr": addr}


# ------------------------------------------------------------------- ELF view

class ArtifactElf:
    def __init__(self, path: Path):
        self.data = Path(path).read_bytes()
        (self.e_entry,) = struct.unpack_from("<Q", self.data, 24)
        (self.e_phoff,) = struct.unpack_from("<Q", self.data, 32)
        (self.e_shoff,) = struct.unpack_from("<Q", self.data, 40)
        (self.e_phentsize,) = struct.unpack_from("<H", self.data, 54)
        (self.e_phnum,) = struct.unpack_from("<H", self.data, 56)
        (self.e_shentsize,) = struct.unpack_from("<H", self.data, 58)
        (self.e_shnum,) = struct.unpack_from("<H", self.data, 60)
        (self.e_shstrndx,) = struct.unpack_from("<H", self.data, 62)
        self.exec_ranges = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, \
                p_memsz = struct.unpack_from("<IIQQQQQ", self.data, off)
            if p_type == 1 and (p_flags & 1):
                self.exec_ranges.append((p_vaddr, p_vaddr + p_memsz))
        self.sections = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            f = struct.unpack_from("<IIQQQQIIQQ", self.data, off)
            self.sections.append({"name_off": f[0], "type": f[1],
                                  "addr": f[3], "offset": f[4],
                                  "size": f[5], "link": f[6]})
        shstr = self.sections[self.e_shstrndx]
        names = self.data[shstr["offset"]:shstr["offset"] + shstr["size"]]
        for sec in self.sections:
            end = names.find(b"\x00", sec["name_off"])
            sec["name"] = names[sec["name_off"]:end].decode("ascii",
                                                           "replace")
        self.symbols = {}
        for sec in self.sections:
            if sec["type"] != 2:
                continue
            strsec = self.sections[sec["link"]]
            strs = self.data[strsec["offset"]:strsec["offset"]
                             + strsec["size"]]
            for i in range(sec["size"] // 24):
                off = sec["offset"] + i * 24
                st_name, st_info, st_other, st_shndx, st_value, st_size = \
                    struct.unpack_from("<IBBHQQ", self.data, off)
                end = strs.find(b"\x00", st_name)
                nm = strs[st_name:end].decode("ascii", "replace")
                if nm:
                    self.symbols[nm] = st_value

    def sym(self, name: str) -> int:
        return int(self.symbols[name])

    def in_exec(self, value: int) -> bool:
        return any(lo <= value < hi for lo, hi in self.exec_ranges)


# ------------------------------------------------------------------ tracer

class TraceState:
    def __init__(self, elf: ArtifactElf, mode: str):
        self.elf = elf
        self.mode = mode
        self.in_syscall = {}
        self.pending = {}
        self.status_fds = set()
        self.clock_calls = 0
        self.fake_base = 1000000
        self.snapshots = []
        self.crash = None
        self.patched_state = False

    def clock_value(self, call_no: int) -> tuple[int, int]:
        if self.mode == "naive-timing" and call_no >= 2:
            return self.fake_base + 5, 0
        sec = self.fake_base + (call_no // 1000)
        nsec = (call_no % 1000) * 1000000
        return sec, nsec

    def neutralize(self) -> bool:
        return self.mode in ("solve", "naive-int3", "naive-checksum",
                             "naive-timing")

    def on_syscall_entry(self, pid: int, regs: dict) -> None:
        nr = regs["orig_rax"]
        self.pending[pid] = {
            "nr": nr, "rdi": regs["rdi"], "rsi": regs["rsi"],
            "rdx": regs["rdx"], "r10": regs["r10"],
        }
        if nr == SYS_openat:
            self.pending[pid]["path"] = read_cstr(pid, regs["rsi"])
            _dbg(f"openat {self.pending[pid]['path']!r}")
        if nr == SYS_mprotect and self.neutralize():
            _dbg(f"mprotect addr={regs['rdi']:#x} len={regs['rsi']} prot={regs['rdx']}")
            self._snapshot(pid, regs)

    def _snapshot(self, pid: int, regs: dict) -> None:
        mat = peek(pid, self.elf.sym("g_material"), 12)
        key = peek(pid, self.elf.sym("g_key"), 32)
        ser = peek(pid, self.elf.sym("g_serial"), 16)
        self.snapshots.append({
            "seq": len(self.snapshots),
            "mprotect": [regs["rdi"], regs["rsi"], regs["rdx"]],
            "material": mat.hex(),
            "key": key.hex(),
            "serial": ser.split(b"\x00", 1)[0].decode("ascii", "replace"),
        })

    def on_syscall_exit(self, pid: int, regs: dict) -> None:
        pend = self.pending.get(pid) or {}
        nr = pend.get("nr")
        if nr == SYS_openat and self.neutralize():
            _dbg(f"openat ret {regs['rax']} path {pend.get('path')!r}")
            if pend.get("path") == "/proc/self/status" and regs["rax"] >= 0:
                self.status_fds.add(regs["rax"])
        elif nr == SYS_read and self.neutralize():
            _dbg(f"read fd={pend.get('rdi')} ret={regs['rax']} tracked={pend.get('rdi') in self.status_fds}")
            if pend.get("rdi") in self.status_fds and regs["rax"] > 0:
                self._patch_status_read(pid, pend["rsi"], regs["rax"])
        elif nr == SYS_clock_gettime and self.neutralize():
            self.clock_calls += 1
            sec, nsec = self.clock_value(self.clock_calls)
            poke(pid, pend["rsi"], struct.pack("<qq", sec, nsec))

    def _patch_status_read(self, pid: int, buf: int, n: int) -> None:
        raw = bytearray(peek(pid, buf, n))
        idx = raw.find(b"TracerPid:")
        if idx >= 0:
            j = idx + 10
            while j < len(raw) and raw[j] in (0x20, 0x09):
                j += 1
            k = j
            while k < len(raw) and 0x30 <= raw[k] <= 0x39:
                k += 1
            for pos in range(j, k):
                raw[pos] = 0x20
            raw[j] = 0x30
            poke(pid, buf, bytes(raw))
        if self.mode == "naive-checksum" and not self.patched_state:
            self.patched_state = True
            addr = self.elf.sym("g_protected_state")
            cur = peek(pid, addr, 1)[0]
            poke(pid, addr, bytes([cur ^ 0xFF]))

    def on_signal_stop(self, pid: int, sig: int) -> None:
        if sig not in (SIGSEGV, SIGILL, SIGFPE):
            return
        regs = get_regs(pid)
        info = get_siginfo(pid)
        stack = peek(pid, regs["rsp"], 512)
        exec_ptrs = []
        for i in range(0, len(stack) - 7, 8):
            v = struct.unpack_from("<Q", stack, i)[0]
            if self.elf.in_exec(v):
                exec_ptrs.append([i, hex(v)])
        self.crash = {
            "signal": sig,
            "si_addr": hex(info.get("si_addr", 0)),
            "si_code": info.get("si_code"),
            "rip": hex(regs["rip"]),
            "rsp": hex(regs["rsp"]),
            "rbp": hex(regs["rbp"]),
            "exec_ptrs_in_stack": exec_ptrs,
        }


def _child_exec(sample: Path, token: str) -> None:
    args = [str(sample), token]
    argv = (ctypes.c_char_p * (len(args) + 1))(
        *[a.encode("utf-8") for a in args], None)
    envp = (ctypes.c_char_p * 2)(b"PATH=/usr/bin:/bin", None)
    libc.execve.argtypes = [ctypes.c_char_p,
                            ctypes.POINTER(ctypes.c_char_p),
                            ctypes.POINTER(ctypes.c_char_p)]
    libc.execve(args[0].encode("utf-8"), argv, envp)


def _resume(pid: int, request: int, data: int = 0) -> None:
    libc.ptrace(request, pid, ctypes.c_void_p(0), ctypes.c_void_p(data))


def _handle_stop(state: TraceState, wpid: int, status: int,
                 threads: set) -> None:
    sig = os.WSTOPSIG(status)
    event = status >> 16
    if sig == 0x85:
        regs = get_regs(wpid)
        if regs["rax"] == 0xFFFFFFFFFFFFFFDA:
            state.on_syscall_entry(wpid, regs)
        else:
            state.on_syscall_exit(wpid, regs)
        _resume(wpid, PTRACE_SYSCALL)
    elif event == 3:
        msg = ctypes.c_ulong(0)
        libc.ptrace(PTRACE_GETEVENTMSG, wpid, ctypes.c_void_p(0),
                    ctypes.byref(msg))
        threads.add(int(msg.value))
        _resume(wpid, PTRACE_SYSCALL)
    elif sig == SIGTRAP and event != 0:
        _resume(wpid, PTRACE_SYSCALL)
    elif sig == SIGSTOP and wpid not in state.in_syscall:
        state.in_syscall[wpid] = True
        _resume(wpid, PTRACE_SYSCALL)
    elif sig in (SIGSEGV, SIGILL, SIGFPE):
        state.on_signal_stop(wpid, sig)
        _resume(wpid, PTRACE_CONT, sig)
    else:
        _resume(wpid, PTRACE_SYSCALL)


def run_traced(sample: Path, mode: str, token: str,
               elf: ArtifactElf) -> dict:
    state = TraceState(elf, mode)
    pid = os.fork()
    if pid == 0:
        os.close(1)
        os.open(os.devnull, os.O_WRONLY)
        os.close(2)
        os.open(os.devnull, os.O_WRONLY)
        libc.ptrace(PTRACE_TRACEME, 0, ctypes.c_void_p(0),
                    ctypes.c_void_p(0))
        _child_exec(sample, token)
        os._exit(127)
    os.waitpid(pid, __WALL)
    libc.ptrace(PTRACE_SETOPTIONS, pid, ctypes.c_void_p(0),
                ctypes.c_void_p(PTRACE_O_TRACECLONE
                                | PTRACE_O_TRACESYSGOOD))
    if mode == "naive-int3":
        poke(pid, elf.sym("kl_unused_anchor"), b"\xCC")
    _resume(pid, PTRACE_SYSCALL)
    threads = {pid}
    exit_code = None
    while threads:
        try:
            wpid, status = os.waitpid(-1, __WALL)
        except ChildProcessError:
            break
        if os.WIFEXITED(status):
            threads.discard(wpid)
            if wpid == pid:
                exit_code = os.WEXITSTATUS(status)
        elif os.WIFSIGNALED(status):
            threads.discard(wpid)
            if wpid == pid and exit_code is None:
                exit_code = -os.WTERMSIG(status)
        elif os.WIFSTOPPED(status):
            _handle_stop(state, wpid, status, threads)
    return _result(state, exit_code)


def _result(state: TraceState, exit_code) -> dict:
    out = {"mode": state.mode, "exit_code": exit_code,
           "snapshots": state.snapshots, "crash": state.crash}
    if state.mode == "solve":
        mat = key = ser = ""
        timeline = []
        for snap in state.snapshots:
            m = snap["material"].strip("0") != ""
            k = snap["key"].strip("0") != ""
            s = snap["serial"] != ""
            timeline.append({"seq": snap["seq"], "mat": m, "key": k,
                             "ser": s})
            if m and not mat:
                mat = snap["material"]
            if k and not key:
                key = snap["key"]
            if s and not ser:
                ser = snap["serial"]
        out["material"] = mat
        out["key"] = key
        out["serial"] = ser
        out["timeline"] = timeline
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="real-sample dynamic solver")
    ap.add_argument("mode", choices=["solve", "naive-tracer", "naive-int3",
                                     "naive-checksum", "naive-timing"])
    ap.add_argument("--sample", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--token", default="00000000")
    args = ap.parse_args(argv)
    elf = ArtifactElf(args.sample)
    result = run_traced(args.sample, args.mode, args.token, elf)
    payload = json.dumps(result, sort_keys=True) + "\n"
    if str(args.out) == "-":
        sys.stdout.write(payload)
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
