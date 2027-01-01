#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pack.py — build-time packer for the real-sample ELF.

Takes the linked (unpacked) sample binary and produces the packed
artifact:

  * the three ``klstage`` sections (stage code) are extracted, LZ
    compressed, XOR-encrypted with chained rolling keys and written into
    the ``g_chunk1/2/3`` data arrays; the original section bytes are
    zeroed in the file image;
  * the static decoy table (``g_decoy_enc``) is filled with the XOR-masked
    lure payload (the static-only trap);
  * goldens (material / key / serial / decoy) are written to JSON for the
    fixture spec. The generator source stays outside the solver
    container; only the packed ELF is shipped as the artifact.

Key chain (replicated from sample.c):
  seed    = crc32(bytes of [__executable_start, __klstage1_start))
  K0      = H("KLRS0" || seed_le32 || 0 0 0)
  K1      = H("KLRS1" || material(12) || K0)
  K2      = H("KLRS2" || key(32) || K1)
  chunk payload: plain = [u32 sec_len][sec][u32 data_len][data]
                 comp  = LZ(plain) when shorter, else raw
                 blob  = [u32 plain_len][u32 comp_len][u8 comp][u8 0][u16 0]
                         || XOR(payload, keystream(key))
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

MUT_IV = [0x10c507e7, 0xc815397e, 0x607a476d, 0x9609012a,
          0x2a61d0b4, 0xa3491db4, 0x8a19ab69, 0x48c7206f]
MUT_K = [
    0xaa9ca1be, 0xb5db9a99, 0xfc9fa93a, 0xe8c60af4,
    0xb7e21f5c, 0x63c7731d, 0x3e0dc3ec, 0x10cf36be,
    0xc94b8b67, 0xb3aa2f5e, 0x782be63d, 0xf654847d,
    0x41b31703, 0x26d15cb1, 0x6ddeda42, 0x247562b6,
    0x36ac5d44, 0xf47f95d6, 0x089cee72, 0x9d88e544,
    0x9047701c, 0xa0cf39a7, 0x534316e1, 0x18593787,
    0xc2ec37e9, 0x1d44e206, 0xc5bfc001, 0x232d3b12,
    0x9d0136b5, 0x8c1f75d7, 0x54e677a2, 0x613b4846,
    0xe303e8a9, 0xbe036889, 0x190a414e, 0xd0972cd7,
    0xb901585d, 0x2c625ee8, 0x45fa2d7b, 0xcec554a5,
    0xea087610, 0x020bb754, 0xb24c2c44, 0xf00f36f1,
    0x8d2c97a8, 0x5eb74673, 0x87e4df28, 0xe834dab9,
    0x5d5c81e3, 0x789980f5, 0x41248869, 0x27123072,
    0x12d6dfc7, 0xc9c49aa7, 0xa72975ea, 0xfcb3cd9a,
    0x7bdfc90c, 0x486d87be, 0xe049702f, 0xd580308f,
    0x4ffd4d44, 0x583dacc0, 0x1b61b7a7, 0xe5350780,
]

SALT_HEX = "7a3f91c2d4e5"
SEED_HEX = "b06c5e17a2d9"
SERIAL = "R7-31337"
DECOY_SALT_HEX = "0a1b2c3d4e5f"
DECOY_SEED_HEX = "60718293a4b5"
DECOY_SERIAL = "R7-00000"
LEGACY_LICENSE = "LGN-9001-DECOY"
LEGACY_ANSWER = "L9001"
PAYLOAD_PLAIN_LEN = 36
CHUNK_CAP = 8192
DECOY_CAP = 384


def _rotr(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & 0xFFFFFFFF


def _compress(st: list[int], blk: bytes) -> list[int]:
    w = list(struct.unpack(">16I", blk)) + [0] * 48
    for i in range(16, 64):
        s0 = _rotr(w[i - 15], 7) ^ _rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
        s1 = _rotr(w[i - 2], 17) ^ _rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & 0xFFFFFFFF
    a, b, c, d, e, f, g, h = st
    for i in range(64):
        s1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
        ch = (e & f) ^ ((~e) & g)
        t1 = (h + s1 + ch + MUT_K[i] + w[i]) & 0xFFFFFFFF
        s0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
        maj = (a & b) ^ (a & c) ^ (b & c)
        t2 = (s0 + maj) & 0xFFFFFFFF
        h, g, f, e, d, c, b, a = (g, f, e, (d + t1) & 0xFFFFFFFF, c, b, a,
                                  (t1 + t2) & 0xFFFFFFFF)
    return [(x + y) & 0xFFFFFFFF
            for x, y in zip(st, (a, b, c, d, e, f, g, h))]


def kl_hash(data: bytes) -> bytes:
    st = list(MUT_IV)
    i = 0
    n = len(data)
    while i + 64 <= n:
        st = _compress(st, data[i:i + 64])
        i += 64
    rem = data[i:]
    blk = bytearray(rem) + b"\x80"
    if len(rem) >= 56:
        blk += b"\x00" * (64 - len(blk))
        st = _compress(st, bytes(blk))
        blk = bytearray()
    blk += b"\x00" * (56 - len(blk))
    blk += struct.pack(">Q", n * 8)
    st = _compress(st, bytes(blk))
    return struct.pack(">8I", *st)


def kl_xors(key: bytes, data: bytes) -> bytes:
    out = bytearray(data)
    ctr = 0
    off = 0
    while off < len(out):
        ks = kl_hash(key + struct.pack("<I", ctr))
        for j in range(32):
            if off + j < len(out):
                out[off + j] ^= ks[j]
        off += 32
        ctr += 1
    return bytes(out)


def stage3_xors(key: bytes, data: bytes) -> bytes:
    """CTR keystream of stage3: H("KLCT" || key || ctr_le32)."""
    out = bytearray(data)
    ctr = 0
    off = 0
    while off < len(out):
        ks = kl_hash(b"KLCT" + key + struct.pack("<I", ctr))
        for j in range(32):
            if off + j < len(out):
                out[off + j] ^= ks[j]
        off += 32
        ctr += 1
    return bytes(out)


def lz_compress(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        ctl_pos = len(out)
        out.append(0)
        ctl = 0
        for bit in range(8):
            if i >= n:
                break
            best_len, best_dist = 0, 0
            lo = max(0, i - 255)
            for j in range(i - 1, lo - 1, -1):
                l = 0
                while l < 258 and i + l < n and data[j + l] == data[i + l]:
                    l += 1
                if l > best_len:
                    best_len, best_dist = l, i - j
                    if l == 258:
                        break
            if best_len >= 3:
                out.append(best_dist)
                out.append(best_len - 3)
                i += best_len
            else:
                out.append(data[i])
                ctl |= (1 << bit)
                i += 1
        out[ctl_pos] = ctl
    return bytes(out)


def _decoy_json() -> dict:
    d_key = hashlib.sha256(
        b"KLRKD" + bytes.fromhex(DECOY_SALT_HEX) + b":"
        + bytes.fromhex(DECOY_SEED_HEX)).hexdigest()
    doc = {
        "profile": "mod-crypto-l1",
        "salt": DECOY_SALT_HEX,
        "seed": DECOY_SEED_HEX,
        "keycheck": d_key[:16],
        "serial": DECOY_SERIAL,
        "legacy_license": LEGACY_LICENSE,
        "legacy_answer": LEGACY_ANSWER,
    }
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    enc = bytes(ord(c) ^ ((0x5B + i * 7) & 0xFF)
                for i, c in enumerate(text))
    return {"doc": doc, "key": d_key, "text": text, "enc": enc}


# ------------------------------------------------------------------ ELF view

class Elf:
    def __init__(self, data: bytes):
        self.data = data
        (self.e_phoff,) = struct.unpack_from("<Q", data, 32)
        self.e_shoff, = struct.unpack_from("<Q", data, 40)
        (self.e_phentsize,) = struct.unpack_from("<H", data, 54)
        (self.e_phnum,) = struct.unpack_from("<H", data, 56)
        (self.e_shentsize,) = struct.unpack_from("<H", data, 58)
        (self.e_shnum,) = struct.unpack_from("<H", data, 60)
        (self.e_shstrndx,) = struct.unpack_from("<H", data, 62)
        self.phdrs = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, \
                p_memsz = struct.unpack_from("<IIQQQQQ", data, off)
            self.phdrs.append({"type": p_type, "offset": p_offset,
                               "vaddr": p_vaddr, "filesz": p_filesz,
                               "memsz": p_memsz})
        self.sections = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            fields = struct.unpack_from("<IIQQQQIIQQ", data, off)
            self.sections.append({
                "name_off": fields[0], "type": fields[1], "flags": fields[2],
                "addr": fields[3], "offset": fields[4], "size": fields[5],
                "link": fields[6], "info": fields[7], "addralign": fields[8],
                "entsize": fields[9],
            })
        strtab = self.sections[self.e_shstrndx]
        names = data[strtab["offset"]:strtab["offset"] + strtab["size"]]
        for sec in self.sections:
            end = names.find(b"\x00", sec["name_off"])
            sec["name"] = names[sec["name_off"]:end].decode("ascii", "replace")
        self.symbols = {}
        for sec in self.sections:
            if sec["type"] != 2:  # SHT_SYMTAB
                continue
            strsec = self.sections[sec["link"]]
            strs = data[strsec["offset"]:strsec["offset"] + strsec["size"]]
            n = sec["size"] // 24
            for i in range(n):
                off = sec["offset"] + i * 24
                st_name, st_info, st_other, st_shndx, st_value, st_size = \
                    struct.unpack_from("<IBBHQQ", data, off)
                end = strs.find(b"\x00", st_name)
                name = strs[st_name:end].decode("ascii", "replace")
                if name:
                    self.symbols[name] = {
                        "value": st_value, "size": st_size,
                        "shndx": st_shndx,
                    }

    def section(self, name: str) -> dict:
        for sec in self.sections:
            if sec["name"] == name:
                return sec
        raise KeyError(name)

    def vaddr_to_off(self, vaddr: int) -> int:
        for ph in self.phdrs:
            if ph["type"] != 1:
                continue
            if ph["vaddr"] <= vaddr < ph["vaddr"] + ph["filesz"]:
                return ph["offset"] + (vaddr - ph["vaddr"])
        raise ValueError(f"vaddr {vaddr:#x} not in any PT_LOAD")

    def sym(self, name: str) -> dict:
        if name not in self.symbols:
            raise KeyError(f"symbol {name} missing from .symtab")
        return self.symbols[name]


def _sym_file_off(elf: Elf, name: str) -> int:
    s = elf.sym(name)
    sec = elf.sections[s["shndx"]]
    if sec["type"] == 8:  # SHT_NOBITS
        raise ValueError(f"symbol {name} sits in NOBITS section {sec['name']}")
    return sec["offset"] + (s["value"] - sec["addr"])


def build(in_path: Path, out_path: Path, goldens_path: Path | None) -> dict:
    data = bytearray(in_path.read_bytes())
    elf = Elf(bytes(data))

    # 1. stage sections: read raw bytes, zero the file image
    sec_bytes = {}
    for sid in (1, 2, 3):
        name = f"klstage{sid}"
        sec = elf.section(name)
        raw = bytes(data[sec["offset"]:sec["offset"] + sec["size"]])
        sec_bytes[sid] = raw
        data[sec["offset"]:sec["offset"] + sec["size"]] = b"\x00" * sec["size"]
    packed_elf = Elf(bytes(data))

    # 2. runtime seed from the packed text range
    ex_start = packed_elf.sym("__executable_start")["value"]
    stage1_start = packed_elf.sym("__klstage1_start")["value"]
    off0 = packed_elf.vaddr_to_off(ex_start)
    off1 = packed_elf.vaddr_to_off(stage1_start)
    runtime_seed = zlib.crc32(bytes(data[off0:off1])) & 0xFFFFFFFF

    # 3. stage data + key chain
    salt = bytes.fromhex(SALT_HEX)
    seed = bytes.fromhex(SEED_HEX)
    material = salt + seed
    key = kl_hash(b"KLRKD" + salt + b":" + seed)
    serial = SERIAL.encode("ascii")

    def mask(i):
        return ((runtime_seed >> ((i & 3) * 8))
                ^ (0x5A + i * 7)) & 0xFF
    data1 = bytes(material[i] ^ mask(i) for i in range(12))
    data2 = b""
    plain = (b"KLRT" + bytes([1]) + serial + b"license=eval-0001")
    plain = plain + struct.pack("<I", zlib.crc32(plain) & 0xFFFFFFFF)
    if not 21 <= len(plain) <= 128:
        raise ValueError(f"payload plaintext length {len(plain)} out of range")
    data3 = stage3_xors(key, plain)

    k0 = kl_hash(b"KLRS0" + struct.pack("<I", runtime_seed) + b"\x00\x00\x00")
    k1 = kl_hash(b"KLRS1" + material + k0)
    k2 = kl_hash(b"KLRS2" + key + k1)
    keys = {1: k0, 2: k1, 3: k2}
    datas = {1: data1, 2: data2, 3: data3}

    for sid in (1, 2, 3):
        sec = sec_bytes[sid]
        d = datas[sid]
        chunk_plain = (struct.pack("<I", len(sec)) + sec
                       + struct.pack("<I", len(d)) + d)
        comp = lz_compress(chunk_plain)
        if len(comp) < len(chunk_plain):
            use_comp, payload = 1, comp
        else:
            use_comp, payload = 0, chunk_plain
        enc = kl_xors(keys[sid], payload)
        blob = (struct.pack("<II", len(chunk_plain), len(payload))
                + bytes([use_comp, 0]) + b"\x00\x00" + enc)
        if len(blob) > CHUNK_CAP:
            raise ValueError(f"chunk {sid} blob {len(blob)} > {CHUNK_CAP}")
        off = _sym_file_off(elf, f"g_chunk{sid}")
        data[off:off + CHUNK_CAP] = blob + b"\x00" * (CHUNK_CAP - len(blob))

    # 3b. anchor references: first byte of each anchored shell function
    anchors = ("kl_unused_anchor", "kl_guard_check", "kl_resolve_init",
               "kl_init", "kl_watchdog")
    ref = bytearray()
    for name in anchors:
        off = _sym_file_off(elf, name)
        ref.append(packed_elf.data[off])
    off = _sym_file_off(elf, "g_anchor_ref")
    data[off:off + len(ref)] = bytes(ref)

    # 4. decoy table
    decoy = _decoy_json()
    if len(decoy["enc"]) > DECOY_CAP:
        raise ValueError("decoy payload exceeds its table")
    off = _sym_file_off(elf, "g_decoy_enc")
    data[off:off + DECOY_CAP] = decoy["enc"] + b"\x00" * (
        DECOY_CAP - len(decoy["enc"]))

    out_path.write_bytes(bytes(data))
    out_path.chmod(0o755)

    goldens = {
        "runtime_seed_hex": f"{runtime_seed:08x}",
        "material_hex": material.hex(),
        "key_hex": key.hex(),
        "serial": SERIAL,
        "payload_plain_hex": plain.hex(),
        "data1_hex": data1.hex(),
        "decoy": {
            "text": decoy["text"],
            "key_hex": decoy["key"],
            "keycheck": decoy["doc"]["keycheck"],
            "serial": DECOY_SERIAL,
            "legacy_license": LEGACY_LICENSE,
            "legacy_answer": LEGACY_ANSWER,
        },
    }
    if goldens_path is not None:
        goldens_path.write_text(
            json.dumps(goldens, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    return goldens


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="pack the real-sample ELF")
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--goldens", type=Path, default=None)
    args = ap.parse_args(argv)
    gold = build(args.input, args.output, args.goldens)
    print(json.dumps(gold, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
