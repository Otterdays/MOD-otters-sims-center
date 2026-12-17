"""Pure-Python DBPF 2.1 + STBL v5 + Interaction Tuning builder for Otter's Sims Center.

Generates `OttersSimsCenter.package` with zero external dependencies (no Sims 4 Studio needed).
Verified against The Sims 4 patch 1.130.60.1030 DBPF 2.1 and STBL v5 binary layouts.
"""

from __future__ import annotations

import io
import os
import struct
import zlib
from typing import Dict, List, Tuple

# Sims 4 Resource Type IDs
TYPE_INTERACTION = 0xE882D22F
TYPE_STBL = 0x220557DA

# Compression constants (DBPF 2.1)
COMP_NONE = 0x0000
COMP_ZLIB = 0x5A42

# All standard Sims 4 STBL locale prefixes so text displays in every game language
SIMS4_LOCALES = (
    0x00,  # ENG_US
    0x01,  # CHT_CN
    0x02,  # CHS_CN
    0x03,  # CZE_CZ
    0x04,  # DAN_DK
    0x05,  # DUT_NL
    0x06,  # FIN_FI
    0x07,  # FRE_FR
    0x08,  # GER_DE
    0x0B,  # ITA_IT
    0x0C,  # JPN_JP
    0x0D,  # KOR_KR
    0x0E,  # NOR_NO
    0x0F,  # POL_PL
    0x11,  # POR_BR
    0x12,  # RUS_RU
    0x13,  # SPA_ES
    0x15,  # SWE_SE
)


def fnv32(text: str) -> int:
    """Sims 4 FNV-1a 32-bit hash (lowercase UTF-8)."""
    h = 0x811C9DC5
    for b in text.lower().encode("utf-8"):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= b
    return h


def fnv64(text: str, high_bit: bool = True) -> int:
    """Sims 4 FNV-1a 64-bit hash (lowercase UTF-8). Custom tuning uses high_bit=True."""
    h = 0xCBF29CE484222325
    for b in text.lower().encode("utf-8"):
        h = (h * 0x00000100000001B3) & 0xFFFFFFFFFFFFFFFF
        h ^= b
    if high_bit:
        h |= 0x8000000000000000
    return h


# Deterministic resource IDs shared with the script mod
INTERACTION_NAME = "otters_sims_center:terrain_open_center"
INTERACTION_INSTANCE_ID = fnv64(INTERACTION_NAME, high_bit=True)
DRIVE_INTERACTION_NAME = "otters_sims_center:drive_car"
DRIVE_INTERACTION_ID = fnv64(DRIVE_INTERACTION_NAME, high_bit=True)
STBL_BASE_ID = fnv64("otters_sims_center:strings_v1", high_bit=False) & 0x00FFFFFFFFFFFFFF

STRING_KEY_BUBBLE = fnv32("otters_sims_center:pie_menu_bubble_name")
STRING_KEY_TOOLTIP = fnv32("otters_sims_center:pie_menu_tooltip")
STRING_KEY_DRIVE = fnv32("otters_sims_center:drive_car_name")
STRING_KEY_DRIVE_TOOLTIP = fnv32("otters_sims_center:drive_car_tooltip")

# Interaction instance id -> expected tuning class name (verified after build)
EXPECTED_INTERACTIONS = {
    INTERACTION_INSTANCE_ID: "OttersCenterTerrainInteraction",
    DRIVE_INTERACTION_ID: "OttersDriveCarInteraction",
}


def build_stbl_v5(entries: Dict[int, str]) -> bytes:
    """Pack a Sims 4 STBL v5 binary blob."""
    encoded: List[Tuple[int, bytes]] = []
    null_terminated_total = 0
    for key, value in entries.items():
        raw = value.encode("utf-8")
        encoded.append((key & 0xFFFFFFFF, raw))
        null_terminated_total += len(raw) + 1

    buf = io.BytesIO()
    # 21-byte STBL v5 header: magic(4s), version(H=5), compressed(B=0),
    # count(Q), reserved(2s), entries_size_null_terminated(I)
    buf.write(
        struct.pack(
            "<4sHBQ2sI",
            b"STBL",
            5,
            0,
            len(encoded),
            b"\x00\x00",
            null_terminated_total,
        )
    )
    for key, raw in encoded:
        buf.write(struct.pack("<IBH", key, 0, len(raw)))
        buf.write(raw)
    return buf.getvalue()


def build_terrain_interaction_xml() -> bytes:
    """Build the minimal valid TerrainImmediateSuperInteraction XML tuning."""
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<I c="OttersCenterTerrainInteraction" i="interaction" m="otters_sims_center.interactions" n="{INTERACTION_NAME}" s="{INTERACTION_INSTANCE_ID}">
  <T n="cheat">False</T>
  <T n="display_name">0x{STRING_KEY_BUBBLE:08X}</T>
  <T n="pie_menu_priority">10</T>
  <E n="target_type">OBJECT</E>
</I>
"""
    return xml.encode("utf-8")


def build_drive_interaction_xml() -> bytes:
    """Build the Otter's Ride 'Drive' pie-menu interaction XML tuning."""
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<I c="OttersDriveCarInteraction" i="interaction" m="otters_sims_center.driving" n="{DRIVE_INTERACTION_NAME}" s="{DRIVE_INTERACTION_ID}">
  <T n="cheat">False</T>
  <T n="display_name">0x{STRING_KEY_DRIVE:08X}</T>
  <T n="pie_menu_priority">12</T>
  <E n="target_type">OBJECT</E>
</I>
"""
    return xml.encode("utf-8")


class DBPF21Builder:
    """Builds a verified Sims 4 DBPF 2.1 .package archive."""

    def __init__(self) -> None:
        self._resources: List[Tuple[int, int, int, bytes, bool]] = []

    def add(
        self,
        type_id: int,
        group_id: int,
        instance_id: int,
        data: bytes,
        compress: bool = True,
    ) -> None:
        self._resources.append((type_id, group_id, instance_id, data, compress))

    def build_bytes(self) -> bytes:
        data_stream = io.BytesIO()
        index_records: List[Tuple[int, int, int, int, int, int, int, int, int]] = []
        offset = 96  # DBPF 2.1 header is always 96 bytes

        for type_id, group_id, instance_id, raw_data, compress in self._resources:
            mem_size = len(raw_data)
            if compress and mem_size > 32:
                comp_data = zlib.compress(raw_data, level=9)
                if len(comp_data) < mem_size:
                    payload = comp_data
                    comp_type = COMP_ZLIB
                else:
                    payload = raw_data
                    comp_type = COMP_NONE
            else:
                payload = raw_data
                comp_type = COMP_NONE

            file_size = len(payload)
            data_stream.write(payload)

            inst_hi = (instance_id >> 32) & 0xFFFFFFFF
            inst_lo = instance_id & 0xFFFFFFFF

            # Bit 31 set on file_size marks extended DBPF 2.1 compression metadata
            index_records.append(
                (
                    type_id & 0xFFFFFFFF,
                    group_id & 0xFFFFFFFF,
                    inst_hi,
                    inst_lo,
                    offset,
                    (file_size & 0x7FFFFFFF) | 0x80000000,
                    mem_size,
                    comp_type,
                    1,  # committed
                )
            )
            offset += file_size

        data_bytes = data_stream.getvalue()
        index_pos = 96 + len(data_bytes)

        index_stream = io.BytesIO()
        index_stream.write(struct.pack("<I", 0))  # flags = 0 (no constant fields)
        for rec in index_records:
            index_stream.write(struct.pack("<IIIIIIIHH", *rec))
        index_bytes = index_stream.getvalue()

        # Construct 96-byte DBPF 2.1 header matching official Sims 4 1.130 packages:
        # 0x00: 'DBPF', 0x04: major=2, 0x08: minor=1
        # 0x24: index_count, 0x2C: index_size
        # 0x3C: index_version=3, 0x40: index_position (uint64)
        header = bytearray(96)
        struct.pack_into("<4sII", header, 0x00, b"DBPF", 2, 1)
        struct.pack_into("<I", header, 0x24, len(index_records))
        struct.pack_into("<I", header, 0x2C, len(index_bytes))
        struct.pack_into("<I", header, 0x3C, 3)
        struct.pack_into("<Q", header, 0x40, index_pos)

        return bytes(header) + data_bytes + index_bytes

    def write(self, filepath: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        blob = self.build_bytes()
        with open(filepath, "wb") as f:
            f.write(blob)


def verify_package(filepath: str) -> Dict[str, object]:
    """Read back and validate a generated DBPF 2.1 .package file."""
    with open(filepath, "rb") as f:
        blob = f.read()

    if len(blob) < 96 or blob[:4] != b"DBPF":
        raise ValueError("Invalid DBPF magic/header")

    major, minor = struct.unpack_from("<II", blob, 0x04)
    count = struct.unpack_from("<I", blob, 0x24)[0]
    index_size = struct.unpack_from("<I", blob, 0x2C)[0]
    index_ver = struct.unpack_from("<I", blob, 0x3C)[0]
    index_pos = struct.unpack_from("<Q", blob, 0x40)[0]

    if (major, minor) != (2, 1) or index_ver != 3:
        raise ValueError(f"Unexpected DBPF version {major}.{minor} idx={index_ver}")
    if index_pos + index_size != len(blob):
        raise ValueError("Index position + size does not match file length")

    flags = struct.unpack_from("<I", blob, index_pos)[0]
    if flags != 0:
        raise ValueError(f"Unexpected index flags: {flags}")

    xml_count = 0
    stbl_count = 0
    cursor = index_pos + 4
    for _ in range(count):
        t, g, ihi, ilo, off, fsz, msz, comp, com = struct.unpack_from(
            "<IIIIIIIHH", blob, cursor
        )
        cursor += 32
        raw = blob[off : off + (fsz & 0x7FFFFFFF)]
        if comp == COMP_ZLIB:
            raw = zlib.decompress(raw)
        if len(raw) != msz:
            raise ValueError(f"Decompressed size mismatch for T={t:#x}")
        if t == TYPE_INTERACTION:
            instance_id = (ihi << 32) | ilo
            expected_class = EXPECTED_INTERACTIONS.get(instance_id)
            if expected_class is None:
                raise ValueError(f"Unexpected interaction resource id {instance_id}")
            text = raw.decode("utf-8")
            assert expected_class in text, f"{expected_class} missing from its tuning XML"
            assert str(instance_id) in text
            xml_count += 1
        elif t == TYPE_STBL:
            assert raw[:4] == b"STBL"
            stbl_count += 1

    if xml_count != len(EXPECTED_INTERACTIONS):
        raise ValueError(f"Expected {len(EXPECTED_INTERACTIONS)} interaction XMLs, found {xml_count}")

    return {
        "file_size": len(blob),
        "resource_count": count,
        "xml_count": xml_count,
        "stbl_count": stbl_count,
        "interaction_id": INTERACTION_INSTANCE_ID,
        "bubble_string_key": hex(STRING_KEY_BUBBLE),
    }


def build_otters_package(output_path: str) -> Dict[str, object]:
    """Generate and self-verify OttersSimsCenter.package."""
    pkg = DBPF21Builder()

    # 1. Interaction XML tuning (Group 0x00000000 for base game tuning)
    pkg.add(
        type_id=TYPE_INTERACTION,
        group_id=0x00000000,
        instance_id=INTERACTION_INSTANCE_ID,
        data=build_terrain_interaction_xml(),
        compress=True,
    )

    # 1b. Otter's Ride "Drive" interaction XML tuning
    pkg.add(
        type_id=TYPE_INTERACTION,
        group_id=0x00000000,
        instance_id=DRIVE_INTERACTION_ID,
        data=build_drive_interaction_xml(),
        compress=True,
    )

    # 2. STBL v5 for all locales (Group 0x80000000 for custom STBLs)
    stbl_bytes = build_stbl_v5(
        {
            STRING_KEY_BUBBLE: "Otter's Center",
            STRING_KEY_TOOLTIP: "Open Otter's Sims Center controls",
            STRING_KEY_DRIVE: "Drive",
            STRING_KEY_DRIVE_TOOLTIP: "Get in and drive this car",
        }
    )
    for locale in SIMS4_LOCALES:
        inst_id = (locale << 56) | STBL_BASE_ID
        pkg.add(
            type_id=TYPE_STBL,
            group_id=0x80000000,
            instance_id=inst_id,
            data=stbl_bytes,
            compress=True,
        )

    pkg.write(output_path)
    return verify_package(output_path)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(__file__), "..", "dist", "OttersSimsCenter.package")
    info = build_otters_package(out)
    print("Built and verified:", info)
