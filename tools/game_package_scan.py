"""Read-only DBPF 2.0/2.1 package scanner for The Sims 4 game files.

Companion to tools/package_builder.py (which only writes). Used to find
resources inside the installed game so we can clone/extend them:

  python tools/game_package_scan.py tuning --keyword car --dir "<Sims 4>/Data/Simulation"
  python tools/game_package_scan.py resource --type 0x01661233 --instance 0x0123... --dir "<Sims 4>/Data/Client"
  python tools/game_package_scan.py types --package "<Sims 4>/Data/Client/ClientFullBuild0.package"

No external dependencies; mirrors the DBPF 2.1 layout documented in
package_builder.py (96-byte header, index at 0x40, 32-byte index entries).
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import zlib

COMP_NONE = 0x0000
COMP_ZLIB = 0x5A42
COMP_INTERNAL = 0xFFFF

TYPE_NAMES = {
    0x62ECC59A: "TUNING_XML",
    0x545AC67A: "SIMDATA",
    0x034AEECB: "CASP",
    0x015A1849: "GEOM",
    0x6B20C4F3: "CLIP",
    0x319E4F1D: "OBJD",
    0x00B2D882: "DDS",
    0x2F7D0004: "PNG",
    0x3C1AF1F2: "THUMB_S",
    0xCD9DE247: "THUMB_M",
    0x5B282D45: "THUMB_L",
    0x220557DA: "STBL",
    0x01661233: "MODL",
    0x01D10F34: "MLOD",
    0x01D0E75D: "MATD",
    0x01D0E6FB: "VBUF",
    0x01D0E70F: "IBUF",
    0x01D0E723: "VRTF",
}


def type_name(type_id: int) -> str:
    return TYPE_NAMES.get(type_id, "{:#010x}".format(type_id))


class DBPFReader:
    """Minimal DBPF 2.0/2.1 reader (header + index only; data read on demand)."""

    def __init__(self, path: str) -> None:
        self.path = path
        with open(path, "rb") as f:
            head = f.read(96)
        if head[:4] != b"DBPF":
            raise ValueError("Not a DBPF package: " + path)
        self.major, self.minor = struct.unpack_from("<II", head, 0x04)
        self.count = struct.unpack_from("<I", head, 0x24)[0]
        self.index_size = struct.unpack_from("<I", head, 0x2C)[0]
        self.index_pos = struct.unpack_from("<Q", head, 0x40)[0]
        self.entries = []  # (type, group, instance, offset, file_size, mem_size, comp)
        self._read_index()

    def _read_index(self) -> None:
        with open(self.path, "rb") as f:
            f.seek(self.index_pos)
            blob = f.read(self.index_size)
        if len(blob) < 4:
            raise ValueError("Truncated index in " + self.path)
        flags = struct.unpack_from("<I", blob, 0)[0]
        at = 4
        const = {}
        for bit, field in ((0, "type"), (1, "group"), (2, "instance_hi")):
            if flags & (1 << bit):
                const[field] = struct.unpack_from("<I", blob, at)[0]
                at += 4
        for _ in range(self.count):
            type_id = const.get("type")
            if type_id is None:
                type_id = struct.unpack_from("<I", blob, at)[0]
                at += 4
            group = const.get("group")
            if group is None:
                group = struct.unpack_from("<I", blob, at)[0]
                at += 4
            inst_hi = const.get("instance_hi")
            if inst_hi is None:
                inst_hi = struct.unpack_from("<I", blob, at)[0]
                at += 4
            inst_lo, offset, file_size, mem_size, comp, _committed = struct.unpack_from(
                "<IIIIHH", blob, at
            )
            at += 20
            instance = (inst_hi << 32) | inst_lo
            self.entries.append(
                (type_id, group, instance, offset, file_size & 0x7FFFFFFF, mem_size, comp)
            )

    def read(self, entry) -> bytes:
        _t, _g, _i, offset, file_size, mem_size, comp = entry
        with open(self.path, "rb") as f:
            f.seek(offset)
            raw = f.read(file_size)
        if comp == COMP_ZLIB:
            raw = zlib.decompress(raw)
        elif comp == COMP_INTERNAL:
            raise ValueError("Internal compression is not supported")
        if mem_size and len(raw) != mem_size:
            raise ValueError("Size mismatch in " + self.path)
        return raw

    def type_counts(self):
        counts = {}
        for e in self.entries:
            counts[e[0]] = counts.get(e[0], 0) + 1
        return counts


def iter_packages(directory: str):
    for dirpath, _dirnames, filenames in os.walk(directory):
        for fn in sorted(filenames):
            if fn.lower().endswith(".package"):
                yield os.path.join(dirpath, fn)


def cmd_types(args) -> None:
    reader = DBPFReader(args.package)
    print(
        "{}: DBPF {}.{} entries={}".format(
            os.path.basename(args.package), reader.major, reader.minor, reader.count
        )
    )
    for type_id, count in sorted(reader.type_counts().items(), key=lambda kv: -kv[1]):
        print("  {:>7}  {}".format(count, type_name(type_id)))


def cmd_resource(args) -> None:
    wanted_type = int(args.type, 0) if args.type else None
    wanted_instance = int(args.instance, 0) if args.instance else None
    sources = [args.package] if args.package else list(iter_packages(args.dir))
    for pkg_path in sources:
        try:
            reader = DBPFReader(pkg_path)
        except Exception as exc:
            print("skip {}: {}".format(pkg_path, exc), file=sys.stderr)
            continue
        for entry in reader.entries:
            type_id, group, instance = entry[0], entry[1], entry[2]
            if wanted_type is not None and type_id != wanted_type:
                continue
            if wanted_instance is not None and instance != wanted_instance:
                continue
            print(
                "{}  type={} group={:#010x} instance={:#018x} size={}".format(
                    os.path.basename(pkg_path), type_name(type_id), group, instance, entry[5]
                )
            )
            if args.dump:
                data = reader.read(entry)
                os.makedirs(os.path.dirname(os.path.abspath(args.dump)), exist_ok=True)
                with open(args.dump, "wb") as f:
                    f.write(data)
                print("  dumped {} bytes -> {}".format(len(data), args.dump))
                return


def cmd_tuning(args) -> None:
    keyword = args.keyword.lower()
    hits = 0
    for pkg_path in iter_packages(args.dir):
        try:
            reader = DBPFReader(pkg_path)
        except Exception as exc:
            print("skip {}: {}".format(pkg_path, exc), file=sys.stderr)
            continue
        for entry in reader.entries:
            if entry[0] != 0x62ECC59A:  # TUNING_XML
                continue
            try:
                data = reader.read(entry)
                text = data.decode("utf-8", "ignore")
            except Exception:
                continue
            if 'i="object"' not in text:
                continue
            # Only match the tuning's own name/class attributes, not arbitrary text
            first_tag = text[text.find("<I ") : text.find(">") + 1] if "<I " in text else ""
            name = ""
            cls = ""
            for token in first_tag.split():
                if token.startswith("n="):
                    name = token[3:].strip('"')
                elif token.startswith("c="):
                    cls = token[3:].strip('"')
            if keyword not in name.lower() and keyword not in cls.lower():
                continue
            print(
                "{}  instance={:#018x}  name={}  class={}".format(
                    os.path.basename(pkg_path), entry[2], name or "?", cls or "?"
                )
            )
            if args.dump_dir:
                os.makedirs(args.dump_dir, exist_ok=True)
                out = os.path.join(args.dump_dir, "{:#018x}.xml".format(entry[2]))
                with open(out, "wb") as f:
                    f.write(data)
            hits += 1
            if args.max and hits >= args.max:
                return
    print("total matches:", hits)


def cmd_grep_tuning(args) -> None:
    """Search an extracted combined-tuning XML for object tunings by keyword."""
    import re

    text = open(args.xml, encoding="utf-8", errors="ignore").read()
    keyword = args.keyword.lower()
    hits = []
    for m in re.finditer(r'<I ([^>]*)i="object"([^>]*)>', text):
        attrs = m.group(1) + m.group(2)
        n = re.search(r'n="([^"]+)"', attrs)
        c = re.search(r'c="([^"]+)"', attrs)
        s = re.search(r's="([^"]+)"', attrs)
        name = n.group(1) if n else "?"
        toks = re.split(r"[^a-z0-9]+", name.lower())
        if keyword not in toks and keyword not in name.lower():
            continue
        hits.append((name, c.group(1) if c else "?", s.group(1) if s else "?"))
    print("matches:", len(hits))
    for name, cls, inst in hits[: args.max]:
        print("  {:45s} class={} instance={}".format(name, cls, inst))


def parse_rcol(data: bytes):
    """Parse an RCOL container header: version, counts, key list, chunk table."""
    version, public, _index3, external, internal = struct.unpack_from("<IIIII", data, 0)
    at = 20
    keys = []
    for _ in range(external + internal):
        inst, type_id, group = struct.unpack_from("<QII", data, at)
        keys.append((inst, type_id, group))
        at += 16
    chunks = []
    for _ in range(internal):
        pos, size = struct.unpack_from("<II", data, at)
        chunks.append((pos, size))
        at += 8
    return {
        "version": version,
        "public": public,
        "external": external,
        "internal": internal,
        "keys": keys,
        "chunks": chunks,
        "header_end": at,
    }


def cmd_rcol(args) -> None:
    """Dump the RCOL chunk structure of a MODL/MLOD resource inside a package."""
    reader = DBPFReader(args.package)
    wanted_type = int(args.type, 0)
    wanted_instance = int(args.instance, 0)
    for entry in reader.entries:
        if entry[0] != wanted_type or entry[2] != wanted_instance:
            continue
        data = reader.read(entry)
        info = parse_rcol(data)
        print(
            "RCOL version={} external={} internal={} header_end={}".format(
                info["version"], info["external"], info["internal"], info["header_end"]
            )
        )
        if args.dump_dir:
            os.makedirs(args.dump_dir, exist_ok=True)
        for idx, (pos, size) in enumerate(info["chunks"]):
            tag = data[pos : pos + 4]
            print("  [{}] pos={} size={} tag={}".format(idx, pos, size, tag))
            if args.dump_dir:
                safe = "".join(ch if ch.isalnum() else "_" for ch in tag.decode("latin-1"))
                out = os.path.join(args.dump_dir, "{:02d}_{}.bin".format(idx, safe))
                with open(out, "wb") as f:
                    f.write(data[pos : pos + size])
        for inst, type_id, group in info["keys"]:
            print("  key inst={:#018x} type={:#010x} group={:#010x}".format(inst, type_id, group))
        return
    print("resource not found")


TYPE_OBJD = 0xC0DB5AE7

OBJD_PROPERTY_NAMES = {
    0xE7F07786: "Name",
    0x790FA4BC: "Tuning",
    0xB994039B: "TuningID",
    0xCADED888: "Icon",
    0xE206AE4F: "Rig",
    0x8A85AFF3: "Slot",
    0x8D20ACC6: "Model",
    0x6C737AD8: "Footprint",
    0xE6E421FB: "Components",
    0xECD5A95F: "MaterialVariant",
    0xAC8E1BC0: "Unknown1",
    0xE4F4FAA4: "SimoleonPrice",
    0x7236BEEA: "PositiveEnvironmentScore",
    0x44FC7512: "NegativeEnvironmentScore",
    0x4233F8A0: "ThumbnailGeometryState",
    0xEC3712E6: "Unknown2",
    0x2172AEBE: "EnvironmentScoreEmotionTags",
    0xDCD08394: "EnvironmentScores",
    0x52F7F4BC: "Unknown3",
    0xAEE67A1C: "IsBaby",
    0xF3936A90: "Unknown4",
}


def parse_objd(data: bytes):
    """Parse an OBJD (ObjectDefinition, 0xC0DB5AE7) resource into a dict."""
    version = struct.unpack_from("<H", data, 0)[0]
    table_pos = struct.unpack_from("<I", data, 2)[0]
    count = struct.unpack_from("<H", data, table_pos)[0]
    info = {"version": version, "name": "", "tuning": "", "tuning_id": 0, "model": [], "properties": []}
    for i in range(count):
        prop_id, offset = struct.unpack_from("<II", data, table_pos + 2 + i * 8)
        at = offset
        if prop_id == 0xE7F07786:  # Name
            n = struct.unpack_from("<i", data, at)[0]
            info["name"] = data[at + 4 : at + 4 + n].decode("ascii", "ignore")
        elif prop_id == 0x790FA4BC:  # Tuning
            n = struct.unpack_from("<i", data, at)[0]
            info["tuning"] = data[at + 4 : at + 4 + n].decode("ascii", "ignore")
        elif prop_id == 0xB994039B:  # TuningID
            info["tuning_id"] = struct.unpack_from("<Q", data, at)[0]
        elif prop_id == 0x8D20ACC6:  # Model
            n = struct.unpack_from("<i", data, at)[0] // 4
            at += 4
            for _ in range(n):
                inst = struct.unpack_from("<Q", data, at)[0]
                inst = ((inst << 32) | (inst >> 32)) & 0xFFFFFFFFFFFFFFFF
                type_id = struct.unpack_from("<I", data, at + 8)[0]
                group = struct.unpack_from("<I", data, at + 12)[0]
                info["model"].append((type_id, group, inst))
                at += 16
        info["properties"].append(OBJD_PROPERTY_NAMES.get(prop_id, "{:#010x}".format(prop_id)))
    return info


def cmd_objd(args) -> None:
    """Find an OBJD by TuningID (or instance) and print its Model TGI list."""
    wanted_tuning = int(args.tuning_id, 0) if args.tuning_id else None
    sources = [args.package] if args.package else list(iter_packages(args.dir))
    seen = 0
    for pkg_path in sources:
        try:
            reader = DBPFReader(pkg_path)
        except Exception:
            continue
        for entry in reader.entries:
            if entry[0] != TYPE_OBJD:
                continue
            try:
                info = parse_objd(reader.read(entry))
            except Exception:
                continue
            seen += 1
            if wanted_tuning is not None and info["tuning_id"] != wanted_tuning:
                continue
            print("{}  objd_instance={:#018x}  tuning_id={}  name={}  tuning={}".format(
                os.path.basename(pkg_path), entry[2], info["tuning_id"], info["name"], info["tuning"]))
            for type_id, group, inst in info["model"]:
                print("    model: type={:#010x} group={:#010x} instance={:#018x}".format(type_id, group, inst))
            print("    properties: {}".format(", ".join(info["properties"])))
            if wanted_tuning is not None:
                return
    print("scanned OBJDs:", seen)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_types = sub.add_parser("types", help="Count resource types in one package")
    p_types.add_argument("--package", required=True)
    p_types.set_defaults(func=cmd_types)

    p_res = sub.add_parser("resource", help="Find a resource by type/instance")
    p_res.add_argument("--type", default=None, help="Resource type, e.g. 0x01661233")
    p_res.add_argument("--instance", default=None, help="Instance id, e.g. 0x80A1...")
    p_res.add_argument("--package", default=None, help="Scan a single package instead of --dir")
    p_res.add_argument("--dir", default=None, help="Directory to scan (recursive)")
    p_res.add_argument("--dump", default=None, help="Write first match to this file")
    p_res.set_defaults(func=cmd_resource)

    p_tun = sub.add_parser("tuning", help="Find object tuning XML by keyword")
    p_tun.add_argument("--keyword", required=True)
    p_tun.add_argument("--dir", required=True)
    p_tun.add_argument("--max", type=int, default=30)
    p_tun.add_argument("--dump-dir", default=None, help="Save matched tuning XML here")
    p_tun.set_defaults(func=cmd_tuning)

    p_grep = sub.add_parser("grep-tuning", help="Search an extracted combined-tuning XML")
    p_grep.add_argument("--xml", required=True)
    p_grep.add_argument("--keyword", required=True)
    p_grep.add_argument("--max", type=int, default=60)
    p_grep.set_defaults(func=cmd_grep_tuning)

    p_rcol = sub.add_parser("rcol", help="Dump RCOL chunk structure of a model resource")
    p_rcol.add_argument("--package", required=True)
    p_rcol.add_argument("--type", required=True, help="e.g. 0x01661233 (MODL)")
    p_rcol.add_argument("--instance", required=True)
    p_rcol.add_argument("--dump-dir", default=None)
    p_rcol.set_defaults(func=cmd_rcol)

    p_objd = sub.add_parser("objd", help="Find an OBJD by TuningID and print its model TGI list")
    p_objd.add_argument("--tuning-id", default=None, help="Tuning instance id, e.g. 14986")
    p_objd.add_argument("--package", default=None, help="Scan a single package")
    p_objd.add_argument("--dir", default=None, help="Directory to scan (recursive)")
    p_objd.set_defaults(func=cmd_objd)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
