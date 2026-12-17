"""Build Otter's Ride: replace a host object's mesh with the Sculta car.

The Sims 4 has no car object, so we take the rideable bicycle (a real object
with ride interactions) and rebuild its MODL resource with our car geometry,
keeping EA's material set, skinning and tuning untouched. The result is an
override package the game loads instead of the original model.

Pipeline
--------
1. Read the host MODL (RCOL) straight out of the installed game.
2. Parse its MLOD (group table) and VRTF (vertex layout).
3. Load the Sculta car OBJ, convert coordinates (Z-up -> Y-up), compute
   normals / cylindrical UVs / tangents, triangulate.
4. Pack vertices in exactly the host's vertex layout and rebuild VBUF/IBUF.
5. Rebuild the MLOD with a single group reusing group 0's material/skin.
6. Reassemble the RCOL with identical chunk order (so all references stay
   valid) and write it into a DBPF package as a model override.

Run:  python tools/car_package_builder.py [--deploy]
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from game_package_scan import DBPFReader  # noqa: E402
from package_builder import DBPF21Builder  # noqa: E402

GAME_ROOT = r"C:\Program Files (x86)\Steam\steamapps\common\The Sims 4"
HOST_MODL_PKG = os.path.join(GAME_ROOT, "Data", "Client", "ClientDeltaBuild0.package")
HOST_MODL_INSTANCE = 0x4EADAD976E3B4880  # object_Vehicle_Bike (rideable bicycle)
TYPE_MODL = 0x01661233

CAR_OBJ = os.path.join(ROOT, "assets", "car", "otter_car.obj")
OUT_PKG = os.path.join(ROOT, "dist", "OttersRide.package")
MODS_DIR = os.path.join(
    os.path.expanduser("~"), "Documents", "Electronic Arts", "The Sims 4", "Mods", "OttersSimsCenter"
)

# VRTF element formats (see SimsWiki 0x01D0E723)
FMT_FLOAT1 = 0x00
FMT_FLOAT2 = 0x01
FMT_FLOAT3 = 0x02
FMT_FLOAT4 = 0x03
FMT_UBYTE4 = 0x04
FMT_COLORUBYTE4 = 0x05
FMT_SHORT2 = 0x06
FMT_SHORT4 = 0x07
FMT_UBYTE4N = 0x08

USAGE_POSITION = 0
USAGE_NORMAL = 1
USAGE_UV = 2
USAGE_BLENDINDEX = 3
USAGE_BLENDWEIGHT = 4
USAGE_TANGENT = 5
USAGE_COLOR = 6


# ---------------------------------------------------------------------------
# RCOL container
# ---------------------------------------------------------------------------
def parse_rcol(data):
    version, public, index3, external, internal = struct.unpack_from("<5I", data, 0)
    at = 20
    keys = []
    for _ in range(external + internal):
        inst, type_id, group = struct.unpack_from("<QII", data, at)
        keys.append((inst, type_id, group))
        at += 16
    chunks = []
    for _ in range(internal):
        pos, size = struct.unpack_from("<2I", data, at)
        chunks.append((pos, size))
        at += 8
    header_end = at
    return {
        "version": version,
        "public": public,
        "index3": index3,
        "external": external,
        "internal": internal,
        "keys": keys,
        "chunks": [(pos, size) for pos, size in chunks],
        "header_end": header_end,
    }


def rebuild_rcol(data, replacements):
    """Rebuild an RCOL container keeping header/keys/chunk order, replacing payloads by index."""
    info = parse_rcol(data)
    header = io_u32(
        info["version"], info["public"], info["index3"], info["external"], info["internal"]
    )
    for inst, type_id, group in info["keys"]:
        header += struct.pack("<QII", inst, type_id, group)

    payloads = []
    for idx, (pos, size) in enumerate(info["chunks"]):
        payloads.append(replacements.get(idx, data[pos : pos + size]))

    table_size = info["internal"] * 8
    offset = len(header) + table_size
    table = b""
    for payload in payloads:
        table += struct.pack("<2I", offset, len(payload))
        offset += len(payload)
    return header + table + b"".join(payloads)


def io_u32(*values):
    return struct.pack("<{}I".format(len(values)), *values)


# ---------------------------------------------------------------------------
# MLOD / VRTF parsing
# ---------------------------------------------------------------------------
def parse_mlod(data):
    tag, version, group_count = struct.unpack_from("<4sII", data, 0)
    assert tag == b"MLOD"
    groups = []
    at = 12
    for _ in range(group_count):
        subset = struct.unpack_from("<I", data, at)[0]
        rec = data[at + 4 : at + 4 + subset]
        fields = struct.unpack_from("<9I", rec, 0)
        min_v, vcount, pcount = struct.unpack_from("<3I", rec, 36)
        bbox = struct.unpack_from("<6f", rec, 48)
        groups.append(
            {
                "name_hash": fields[0],
                "material": fields[1],
                "vfmt": fields[2],
                "vbuf": fields[3],
                "ibuf": fields[4],
                "flags": fields[5],
                "stream_offset": fields[6],
                "start_index": fields[8],
                "vcount": vcount,
                "pcount": pcount,
                "bbox": bbox,
                "record": rec,
            }
        )
        at += 4 + subset
    return {"version": version, "groups": groups}


def build_mlod(version, group, vcount, pcount, bbox):
    rec = bytearray(group["record"])
    struct.pack_into("<I", rec, 24, 0)  # stream offset
    struct.pack_into("<I", rec, 28, 0)  # start vertex
    struct.pack_into("<I", rec, 32, 0)  # start index
    struct.pack_into("<I", rec, 36, 0)  # min vertex index
    struct.pack_into("<I", rec, 40, vcount)
    struct.pack_into("<I", rec, 44, pcount)
    struct.pack_into("<6f", rec, 48, *bbox)
    return b"MLOD" + struct.pack("<II", version, 1) + struct.pack("<I", len(rec)) + bytes(rec)


def parse_vrtf(data):
    tag, version, stride, count, extended = struct.unpack_from("<4sIIII", data, 0)
    assert tag == b"VRTF" and not extended
    elements = []
    for i in range(count):
        usage, usage_index, fmt, offset = struct.unpack_from("<4B", data, 20 + i * 4)
        elements.append({"usage": usage, "index": usage_index, "format": fmt, "offset": offset})
    return {"version": version, "stride": stride, "elements": elements}


# ---------------------------------------------------------------------------
# OBJ loading and vertex attribute generation
# ---------------------------------------------------------------------------
def read_obj(path):
    verts = []
    tris = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "v":
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif parts[0] == "f":
                idx = [int(p.split("/")[0]) - 1 for p in parts[1:]]
                for i in range(1, len(idx) - 1):
                    tris.append((idx[0], idx[i], idx[i + 1]))
    return verts, tris


def convert_axes(verts):
    """Sculta is Z-up with Y = length; TS4 object space is Y-up with Z = length."""
    return [(x, z, y) for (x, y, z) in verts]


def normalize(v):
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length < 1e-12:
        return (0.0, 1.0, 0.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def compute_attributes(verts, tris):
    """Per-vertex smooth normals plus cylindrical UVs and tangents."""
    normals = [[0.0, 0.0, 0.0] for _ in verts]
    tangents = [[0.0, 0.0, 0.0] for _ in verts]
    uvs = [None] * len(verts)
    heights = [v[1] for v in verts]
    min_h, max_h = min(heights), max(heights)
    span = max(max_h - min_h, 1e-6)
    for i, (x, y, z) in enumerate(verts):
        u = (math.atan2(x, z) / (2.0 * math.pi)) + 0.5
        v = (y - min_h) / span
        uvs[i] = (u, v)
    for a, b, c in tris:
        pa, pb, pc = verts[a], verts[b], verts[c]
        e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        nx = e1[1] * e2[2] - e1[2] * e2[1]
        ny = e1[2] * e2[0] - e1[0] * e2[2]
        nz = e1[0] * e2[1] - e1[1] * e2[0]
        for vi in (a, b, c):
            normals[vi][0] += nx
            normals[vi][1] += ny
            normals[vi][2] += nz
        # UV-space tangent
        ua, va = uvs[a]
        ub, vb = uvs[b]
        uc, vc = uvs[c]
        du1, dv1 = ub - ua, vb - va
        du2, dv2 = uc - ua, vc - va
        det = du1 * dv2 - du2 * dv1
        if abs(det) > 1e-10:
            r = 1.0 / det
            tx = (e1[0] * dv2 - e2[0] * dv1) * r
            ty = (e1[1] * dv2 - e2[1] * dv1) * r
            tz = (e1[2] * dv2 - e2[2] * dv1) * r
            for vi in (a, b, c):
                tangents[vi][0] += tx
                tangents[vi][1] += ty
                tangents[vi][2] += tz
    out = []
    for i in range(len(verts)):
        n = normalize(normals[i])
        t = tangents[i]
        # Gram-Schmidt against the normal
        d = t[0] * n[0] + t[1] * n[1] + t[2] * n[2]
        t = (t[0] - n[0] * d, t[1] - n[1] * d, t[2] - n[2] * d)
        if abs(t[0]) + abs(t[1]) + abs(t[2]) < 1e-9:
            t = (1.0, 0.0, 0.0)
        out.append({"normal": n, "uv": uvs[i], "tangent": normalize(t)})
    return out


# ---------------------------------------------------------------------------
# Vertex packing
# ---------------------------------------------------------------------------
def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def encode_short4(value, scale):
    x, y, z = value
    return struct.pack(
        "<3hH",
        int(round(clamp(x * scale, -32767, 32767))),
        int(round(clamp(y * scale, -32767, 32767))),
        int(round(clamp(z * scale, -32767, 32767))),
        int(scale),
    )


def encode_ubyte4n(value, w=255):
    r = [clamp(int(round((c * 0.5 + 0.5) * 255)), 0, 255) for c in value]
    return struct.pack("<4B", r[0], r[1], r[2], w)


def encode_short2(value):
    u, v = value
    return struct.pack("<2h", int(round(clamp(u, 0.0, 1.0) * 32767)), int(round(clamp(v, 0.0, 1.0) * 32767)))


def pack_vertex(position, attrs, vrtf, pos_scale):
    buf = bytearray(vrtf["stride"])
    for el in vrtf["elements"]:
        usage = el["usage"]
        fmt = el["format"]
        off = el["offset"]
        if usage == USAGE_POSITION:
            if fmt == FMT_SHORT4:
                buf[off : off + 8] = encode_short4(position, pos_scale)
            elif fmt == FMT_FLOAT3:
                buf[off : off + 12] = struct.pack("<3f", *position)
            else:
                raise ValueError("unsupported position format {}".format(fmt))
        elif usage == USAGE_NORMAL:
            if fmt == FMT_UBYTE4N:
                buf[off : off + 4] = encode_ubyte4n(attrs["normal"])
            elif fmt == FMT_COLORUBYTE4:
                buf[off : off + 4] = encode_ubyte4n(attrs["normal"])
            else:
                raise ValueError("unsupported normal format {}".format(fmt))
        elif usage == USAGE_UV:
            if fmt == FMT_SHORT2:
                buf[off : off + 4] = encode_short2(attrs["uv"])
            elif fmt == FMT_FLOAT2:
                buf[off : off + 8] = struct.pack("<2f", *attrs["uv"])
            else:
                raise ValueError("unsupported uv format {}".format(fmt))
        elif usage == USAGE_BLENDINDEX:
            buf[off : off + 4] = struct.pack("<4B", 0, 0, 0, 0)
        elif usage == USAGE_BLENDWEIGHT:
            buf[off : off + 4] = struct.pack("<4B", 255, 0, 0, 0)
        elif usage == USAGE_TANGENT:
            if fmt == FMT_UBYTE4N:
                buf[off : off + 4] = encode_ubyte4n(attrs["tangent"], w=255)
            else:
                raise ValueError("unsupported tangent format {}".format(fmt))
        elif usage == USAGE_COLOR:
            buf[off : off + 4] = struct.pack("<4B", 255, 255, 255, 255)
    return bytes(buf)


# ---------------------------------------------------------------------------
# Host model extraction
# ---------------------------------------------------------------------------
def read_host_model():
    reader = DBPFReader(HOST_MODL_PKG)
    for entry in reader.entries:
        if entry[0] == TYPE_MODL and entry[2] == HOST_MODL_INSTANCE:
            return reader.read(entry)
    raise RuntimeError("Host MODL {:#x} not found in {}".format(HOST_MODL_INSTANCE, HOST_MODL_PKG))


def private_ref(ref, base):
    if ref != 0 and (ref & 0xF0000000) == 0x10000000:
        return base + (ref & 0x0FFFFFFF)
    return None


# ---------------------------------------------------------------------------
# Main build
# ---------------------------------------------------------------------------
def build(deploy=False):
    host = read_host_model()
    info = parse_rcol(host)
    chunks = {i: host[p : p + s] for i, (p, s) in enumerate(info["chunks"])}

    mlod = parse_mlod(chunks[1])
    g0 = mlod["groups"][0]
    vrtf_idx = private_ref(g0["vfmt"], 1)
    vrtf = parse_vrtf(chunks[vrtf_idx])
    print("host MLOD groups={} group0 vcount={} pcount={} stride={}".format(
        len(mlod["groups"]), g0["vcount"], g0["pcount"], vrtf["stride"]))

    verts, tris = read_obj(CAR_OBJ)
    verts = convert_axes(verts)
    attrs = compute_attributes(verts, tris)
    pos_scale = min(32767, int(32000 / max(max(abs(c) for c in v) for v in verts)))
    print("car mesh verts={} tris={} pos_scale={}".format(len(verts), len(tris), pos_scale))

    vertex_data = b"".join(
        pack_vertex(verts[i], attrs[i], vrtf, pos_scale) for i in range(len(verts))
    )
    indices = [idx for tri in tris for idx in tri]
    assert max(indices) < 65536, "mesh needs u32 indices"

    minx = min(v[0] for v in verts)
    miny = min(v[1] for v in verts)
    minz = min(v[2] for v in verts)
    maxx = max(v[0] for v in verts)
    maxy = max(v[1] for v in verts)
    maxz = max(v[2] for v in verts)

    vbuf = b"VBUF" + struct.pack("<III", 0x101, 0, 0) + vertex_data
    ibuf = b"IBUF" + struct.pack("<III", 2, 1, 0) + struct.pack("<{}H".format(len(indices)), *indices)
    new_mlod = build_mlod(
        mlod["version"], g0, len(verts), len(tris), (minx, miny, minz, maxx, maxy, maxz)
    )

    print("VBUF {} bytes, IBUF {} bytes, MLOD {} bytes".format(len(vbuf), len(ibuf), len(new_mlod)))

    rebuilt = rebuild_rcol(host, {1: new_mlod, 4: vbuf, 5: ibuf})

    # Self-verify the rebuilt container
    check = parse_rcol(rebuilt)
    assert check["internal"] == info["internal"]
    assert check["keys"] == info["keys"]
    for idx, (pos, size) in enumerate(check["chunks"]):
        if idx in (1, 4, 5):
            assert size == len({1: new_mlod, 4: vbuf, 5: ibuf}[idx])
        else:
            assert rebuilt[pos : pos + size] == host[info["chunks"][idx][0] : info["chunks"][idx][0] + size]
    print("RCOL rebuilt & verified: {} bytes".format(len(rebuilt)))

    pkg = DBPF21Builder()
    pkg.add(type_id=TYPE_MODL, group_id=0x00000000, instance_id=HOST_MODL_INSTANCE, data=rebuilt, compress=True)
    os.makedirs(os.path.dirname(OUT_PKG), exist_ok=True)
    pkg.write(OUT_PKG)
    print("Wrote", OUT_PKG, os.path.getsize(OUT_PKG), "bytes")

    # Verify the package reads back
    reader = DBPFReader(OUT_PKG)
    assert len(reader.entries) == 1
    entry = reader.entries[0]
    assert entry[0] == TYPE_MODL and entry[2] == HOST_MODL_INSTANCE
    assert reader.read(entry) == rebuilt
    print("Package verified: 1 MODL override resource at", hex(HOST_MODL_INSTANCE))

    if deploy:
        os.makedirs(MODS_DIR, exist_ok=True)
        dst = os.path.join(MODS_DIR, "OttersRide.package")
        with open(OUT_PKG, "rb") as src, open(dst, "wb") as out:
            out.write(src.read())
        print("Deployed to", dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deploy", action="store_true")
    args = ap.parse_args()
    build(deploy=args.deploy)


if __name__ == "__main__":
    main()
