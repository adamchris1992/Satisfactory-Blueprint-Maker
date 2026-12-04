"""
UE5 FPropertyTag builders for Satisfactory SaveVersion 60+ blueprints.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import Sequence

from sbp_format import (
    BinaryWriter,
    BlueprintFile,
    PropertyTag,
    PropertyTypeNode,
)

# Template constants cached from Machine_ref/Smelter_ref.sbp
_SAMPLE_PATH = Path(__file__).parent / "Machine_ref" / "Smelter_ref.sbp"
_TEMPLATE_CACHE: dict[str, bytes] = {}


def _load_template_bytes() -> dict[str, bytes]:
    if _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE
    bp = BlueprintFile.from_bytes(_SAMPLE_PATH.read_bytes())
    _TEMPLATE_CACHE["extra_header_bytes"] = bp.extra_header_bytes
    _TEMPLATE_CACHE["header_version"] = bp.header_version
    _TEMPLATE_CACHE["save_version"] = bp.save_version
    _TEMPLATE_CACHE["build_version"] = bp.build_version
    smelter_body = bp.bodies[0]
    for p in smelter_body.properties:
        if p.name == "BuiltBy":
            _TEMPLATE_CACHE["BuiltBy"] = p.raw_value
        elif p.name == "mCustomizationData":
            _TEMPLATE_CACHE["mCustomizationData"] = p.raw_value
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1 and "Splitter" in h.type_path:
            for p in b.properties:
                if p.name == "mSavedDirections":
                    _TEMPLATE_CACHE["Splitter_mSavedDirections"] = p
        elif h.obj_type == 1 and "Merger" in h.type_path:
            for p in b.properties:
                if p.name == "mSavedDirections":
                    _TEMPLATE_CACHE["Merger_mSavedDirections"] = p
        elif h.obj_type == 0 and h.instance_name.endswith(".StorageInventory"):
            if "Splitter" in h.instance_name:
                _TEMPLATE_CACHE["Splitter_StorageProps"] = list(b.properties)
            elif "Merger" in h.instance_name:
                _TEMPLATE_CACHE["Merger_StorageProps"] = list(b.properties)
    return _TEMPLATE_CACHE


def get_attachment_template_props(kind: str) -> tuple[PropertyTag | None, list[PropertyTag]]:
    """Return (mSavedDirections, StorageInventory properties) from Smelter_ref for 'Splitter' or 'Merger'."""
    t = _load_template_bytes()
    return t.get(f"{kind}_mSavedDirections"), list(t.get(f"{kind}_StorageProps", []))


def get_template_header_meta() -> tuple[int, int, int, bytes]:
    t = _load_template_bytes()
    return (
        int(t["header_version"]),
        int(t["save_version"]),
        int(t["build_version"]),
        t["extra_header_bytes"],
    )


def make_object_prop(name: str, level: str, path: str) -> PropertyTag:
    w = BinaryWriter()
    w.fobj_ref((level, path))
    raw = w.to_bytes()
    return PropertyTag(
        name=name,
        prop_type=PropertyTypeNode("ObjectProperty"),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def make_float_prop(name: str, value: float) -> PropertyTag:
    raw = struct.pack("<f", value)
    return PropertyTag(
        name=name,
        prop_type=PropertyTypeNode("FloatProperty"),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def make_int_prop(name: str, value: int) -> PropertyTag:
    raw = struct.pack("<i", value)
    return PropertyTag(
        name=name,
        prop_type=PropertyTypeNode("IntProperty"),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def make_object_array_prop(name: str, refs: Sequence[tuple[str, str]]) -> PropertyTag:
    w = BinaryWriter()
    w.u32(len(refs))
    for ref in refs:
        w.fobj_ref(ref)
    raw = w.to_bytes()
    return PropertyTag(
        name=name,
        prop_type=PropertyTypeNode("ArrayProperty", [PropertyTypeNode("ObjectProperty")]),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def make_built_by_prop() -> PropertyTag:
    t = _load_template_bytes()
    raw = t["BuiltBy"]
    return PropertyTag(
        name="BuiltBy",
        prop_type=PropertyTypeNode(
            "StructProperty",
            [PropertyTypeNode("PlayerInfoHandle", [PropertyTypeNode("/Script/FactoryGame")])],
        ),
        size=len(raw),
        flags=8,
        raw_value=raw,
    )


def make_customization_prop() -> PropertyTag:
    t = _load_template_bytes()
    raw = t["mCustomizationData"]
    return PropertyTag(
        name="mCustomizationData",
        prop_type=PropertyTypeNode(
            "StructProperty",
            [
                PropertyTypeNode(
                    "FactoryCustomizationData",
                    [PropertyTypeNode("/Script/FactoryGame")],
                )
            ],
        ),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def _write_vector_prop(
    w: BinaryWriter,
    name: str,
    vec: tuple[float, float, float],
    array_index: int | None = None,
) -> None:
    raw = struct.pack("<3d", float(vec[0]), float(vec[1]), float(vec[2]))
    flags = 0x08 | (0x01 if array_index is not None else 0x00)
    tag = PropertyTag(
        name=name,
        prop_type=PropertyTypeNode(
            "StructProperty",
            [PropertyTypeNode("Vector", [PropertyTypeNode("/Script/CoreUObject")])],
        ),
        size=len(raw),
        flags=flags,
        raw_value=raw,
    )
    w.fstr(tag.name)
    tag.prop_type.write(w)
    w.u32(len(tag.raw_value))
    w.u8(tag.flags)
    if array_index is not None:
        w.u32(array_index)
    w.write_bytes(tag.raw_value)


def make_spline_data_prop(
    start_loc: tuple[float, float, float],
    end_loc: tuple[float, float, float],
) -> PropertyTag:
    """Build mSplineData ArrayProperty<StructProperty(SplinePointData)> for a straight belt."""
    dx = end_loc[0] - start_loc[0]
    dy = end_loc[1] - start_loc[1]
    dz = end_loc[2] - start_loc[2]
    # Tangent vector proportional to segment length
    tangent = (dx, dy, dz)
    return make_multi_spline_data_prop([start_loc, end_loc], [tangent, tangent])


def make_multi_spline_data_prop(
    points: Sequence[tuple[float, float, float]],
    tangents: Sequence[tuple[float, float, float]] | None = None,
) -> PropertyTag:
    """Build mSplineData ArrayProperty<StructProperty(SplinePointData)> for N spline points."""
    w = BinaryWriter()
    w.u32(len(points))
    for i, loc in enumerate(points):
        if tangents is not None:
            tan = tangents[i]
        else:
            p_prev = points[max(0, i - 1)]
            p_next = points[min(len(points) - 1, i + 1)]
            tan = (
                (p_next[0] - p_prev[0]) * 0.5,
                (p_next[1] - p_prev[1]) * 0.5,
                (p_next[2] - p_prev[2]) * 0.5,
            )
        _write_vector_prop(w, "Location", loc)
        _write_vector_prop(w, "ArriveTangent", tan)
        _write_vector_prop(w, "LeaveTangent", tan)
        w.fstr("None")
    raw = w.to_bytes()
    return PropertyTag(
        name="mSplineData",
        prop_type=PropertyTypeNode(
            "ArrayProperty",
            [
                PropertyTypeNode(
                    "StructProperty",
                    [PropertyTypeNode("SplinePointData", [PropertyTypeNode("/Script/Engine")])],
                )
            ],
        ),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )


def make_wire_instances_prop(
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> tuple[PropertyTag, float]:
    """Build mWireInstances ArrayProperty<StructProperty(WireInstance)> and return length."""
    dx = p1[0] - p2[0]
    dy = p1[1] - p2[1]
    dz = p1[2] - p2[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)

    w = BinaryWriter()
    w.u32(1)  # 1 WireInstance
    _write_vector_prop(w, "Locations", p1)
    _write_vector_prop(w, "Locations", p2, array_index=1)
    _write_vector_prop(w, "CachedRelativeLocations", (dx, dy, dz))
    _write_vector_prop(w, "CachedRelativeLocations", (0.0, 0.0, 0.0), array_index=1)
    w.fstr("None")
    raw = w.to_bytes()
    tag = PropertyTag(
        name="mWireInstances",
        prop_type=PropertyTypeNode(
            "ArrayProperty",
            [
                PropertyTypeNode(
                    "StructProperty",
                    [PropertyTypeNode("WireInstance", [PropertyTypeNode("/Script/FactoryGame")])],
                )
            ],
        ),
        size=len(raw),
        flags=0,
        raw_value=raw,
    )
    return tag, length
