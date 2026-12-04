"""
Satisfactory (.sbp / .sbpcfg) Binary Parser and Serializer (UE5 / SaveVersion 60+).

Supports lossless round-trip parsing and serialization of Satisfactory 1.x
blueprints, including UE5 FPropertyTag property trees, Actor/Component headers,
and zlib-compressed chunk streams.
"""

from __future__ import annotations

import io
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CHUNK_MAGIC = 0x9E2A83C1
ARCHIVE_TAG = 0x22222222
MAX_CHUNK_SIZE = 131072
COMPRESSOR_ZLIB = 3


class BinaryReader:
    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    @property
    def remaining(self) -> int:
        return len(self.data) - self.pos

    def read_bytes(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise EOFError(f"Requested {n} bytes at {self.pos}, only {self.remaining} left")
        out = self.data[self.pos : self.pos + n]
        self.pos += n
        return out

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def u64(self) -> int:
        v = struct.unpack_from("<Q", self.data, self.pos)[0]
        self.pos += 8
        return v

    def f32(self) -> float:
        v = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return v

    def f64(self) -> float:
        v = struct.unpack_from("<d", self.data, self.pos)[0]
        self.pos += 8
        return v

    def fstr(self) -> str:
        length = self.i32()
        if length == 0:
            return ""
        if length > 0:
            raw = self.read_bytes(length)
            return raw[:-1].decode("utf-8", errors="replace")
        char_count = -length
        raw = self.read_bytes(char_count * 2)
        return raw[:-2].decode("utf-16-le", errors="replace")

    def fobj_ref(self) -> tuple[str, str]:
        return (self.fstr(), self.fstr())


class BinaryWriter:
    def __init__(self) -> None:
        self.buf = io.BytesIO()

    def write_bytes(self, b: bytes) -> None:
        self.buf.write(b)

    def u8(self, v: int) -> None:
        self.buf.write(struct.pack("<B", v))

    def i32(self, v: int) -> None:
        self.buf.write(struct.pack("<i", v))

    def u32(self, v: int) -> None:
        self.buf.write(struct.pack("<I", v))

    def u64(self, v: int) -> None:
        self.buf.write(struct.pack("<Q", v))

    def f32(self, v: float) -> None:
        self.buf.write(struct.pack("<f", v))

    def f64(self, v: float) -> None:
        self.buf.write(struct.pack("<d", v))

    def fstr(self, s: str) -> None:
        if not s:
            self.i32(0)
            return
        try:
            encoded = s.encode("ascii")
            self.i32(len(encoded) + 1)
            self.buf.write(encoded + b"\x00")
        except UnicodeEncodeError:
            encoded = s.encode("utf-16-le")
            self.i32(-(len(s) + 1))
            self.buf.write(encoded + b"\x00\x00")

    def fobj_ref(self, ref: tuple[str, str]) -> None:
        self.fstr(ref[0])
        self.fstr(ref[1])

    def to_bytes(self) -> bytes:
        return self.buf.getvalue()


@dataclass
class BlueprintConfig:
    """Represents a .sbpcfg blueprint metadata/icon configuration file."""

    version: int = 6
    description: str = ""
    icon_id: int = 4
    color: tuple[float, float, float, float] = (0.107023, 0.434154, 0.558340, 1.0)
    icon_library_path: str = "/Game/FactoryGame/-Shared/Blueprint/IconLibrary"
    icon_library_name: str = "IconLibrary"
    tail: bytes = b"\x06\x00\x00\x00\x00"

    @classmethod
    def from_bytes(cls, data: bytes) -> "BlueprintConfig":
        r = BinaryReader(data)
        version = r.u32()
        description = r.fstr()
        icon_id = r.i32()
        color = (r.f32(), r.f32(), r.f32(), r.f32())
        icon_library_path = r.fstr()
        icon_library_name = r.fstr()
        tail = r.read_bytes(r.remaining)
        return cls(
            version=version,
            description=description,
            icon_id=icon_id,
            color=color,
            icon_library_path=icon_library_path,
            icon_library_name=icon_library_name,
            tail=tail,
        )

    def to_bytes(self) -> bytes:
        w = BinaryWriter()
        w.u32(self.version)
        w.fstr(self.description)
        w.i32(self.icon_id)
        for c in self.color:
            w.f32(c)
        w.fstr(self.icon_library_path)
        w.fstr(self.icon_library_name)
        w.write_bytes(self.tail)
        return w.to_bytes()


@dataclass
class PropertyTypeNode:
    name: str
    inner: list["PropertyTypeNode"] = field(default_factory=list)

    @classmethod
    def read(cls, r: BinaryReader) -> "PropertyTypeNode":
        name = r.fstr()
        inner_count = r.u32()
        inner = [cls.read(r) for _ in range(inner_count)]
        return cls(name=name, inner=inner)

    def write(self, w: BinaryWriter) -> None:
        w.fstr(self.name)
        w.u32(len(self.inner))
        for child in self.inner:
            child.write(w)


@dataclass
class PropertyTag:
    """UE5 FPropertyTag + raw payload bytes (for lossless round-trip)."""

    name: str
    prop_type: PropertyTypeNode
    size: int
    flags: int
    raw_value: bytes

    @classmethod
    def read_list(cls, r: BinaryReader) -> tuple[int, list["PropertyTag"]]:
        leading_byte = r.u8()
        tags: list[PropertyTag] = []
        while True:
            name = r.fstr()
            if name == "None":
                break
            prop_type = PropertyTypeNode.read(r)
            size = r.u32()
            flags = r.u8()
            # Some flags (e.g. HasArrayIndex=0x01, HasPropertyGuid=0x02, HasBinaryOrNative=...)
            # In SaveVersion 60, we check if flags has extra header bytes if needed;
            # standard flags=0 has 0 extra bytes before payload.
            raw_value = r.read_bytes(size)
            tags.append(
                cls(
                    name=name,
                    prop_type=prop_type,
                    size=size,
                    flags=flags,
                    raw_value=raw_value,
                )
            )
        return leading_byte, tags

    @staticmethod
    def write_list(w: BinaryWriter, leading_byte: int, tags: list["PropertyTag"]) -> None:
        w.u8(leading_byte)
        for tag in tags:
            w.fstr(tag.name)
            tag.prop_type.write(w)
            w.u32(len(tag.raw_value))
            w.u8(tag.flags)
            w.write_bytes(tag.raw_value)
        w.fstr("None")


@dataclass
class BlueprintObjectHeader:
    obj_type: int  # 1 = Actor, 0 = Component
    type_path: str
    root_object: str
    instance_name: str
    flags: int
    # Actor fields (obj_type == 1)
    need_transform: int = 0
    rotation: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    was_placed_in_level: int = 0
    # Component field (obj_type == 0)
    outer_path_name: str = ""

    @classmethod
    def read(cls, r: BinaryReader) -> "BlueprintObjectHeader":
        obj_type = r.u32()
        type_path = r.fstr()
        root_object = r.fstr()
        instance_name = r.fstr()
        flags = r.u32()
        if obj_type == 1:
            need_transform = r.u32()
            rot = (r.f32(), r.f32(), r.f32(), r.f32())
            trans = (r.f32(), r.f32(), r.f32())
            scale = (r.f32(), r.f32(), r.f32())
            was_placed = r.u32()
            return cls(
                obj_type=obj_type,
                type_path=type_path,
                root_object=root_object,
                instance_name=instance_name,
                flags=flags,
                need_transform=need_transform,
                rotation=rot,
                translation=trans,
                scale=scale,
                was_placed_in_level=was_placed,
            )
        elif obj_type == 0:
            outer_path = r.fstr()
            return cls(
                obj_type=obj_type,
                type_path=type_path,
                root_object=root_object,
                instance_name=instance_name,
                flags=flags,
                outer_path_name=outer_path,
            )
        else:
            raise ValueError(f"Unsupported object type {obj_type}")

    def write(self, w: BinaryWriter) -> None:
        w.u32(self.obj_type)
        w.fstr(self.type_path)
        w.fstr(self.root_object)
        w.fstr(self.instance_name)
        w.u32(self.flags)
        if self.obj_type == 1:
            w.u32(self.need_transform)
            for v in self.rotation:
                w.f32(v)
            for v in self.translation:
                w.f32(v)
            for v in self.scale:
                w.f32(v)
            w.u32(self.was_placed_in_level)
        else:
            w.fstr(self.outer_path_name)


@dataclass
class BlueprintObjectBody:
    """Object body: Actor (parent + components + properties + tail) or Component (properties + tail)."""

    obj_type: int
    parent_ref: tuple[str, str] | None = None
    component_refs: list[tuple[str, str]] = field(default_factory=list)
    leading_byte: int = 0
    properties: list[PropertyTag] = field(default_factory=list)
    trailing_bytes: bytes = b"\x00\x00\x00\x00"
    raw_fallback: bytes | None = None  # Used only if property list could not be parsed cleanly

    @classmethod
    def read(cls, data: bytes, obj_type: int) -> "BlueprintObjectBody":
        r = BinaryReader(data)
        parent_ref = None
        component_refs: list[tuple[str, str]] = []
        if obj_type == 1:
            parent_ref = r.fobj_ref()
            comp_count = r.u32()
            component_refs = [r.fobj_ref() for _ in range(comp_count)]

        saved_pos = r.pos
        try:
            leading_byte, props = PropertyTag.read_list(r)
            trailing = r.read_bytes(r.remaining)
            return cls(
                obj_type=obj_type,
                parent_ref=parent_ref,
                component_refs=component_refs,
                leading_byte=leading_byte,
                properties=props,
                trailing_bytes=trailing,
            )
        except Exception:
            return cls(
                obj_type=obj_type,
                parent_ref=parent_ref,
                component_refs=component_refs,
                raw_fallback=data[saved_pos:],
            )

    def to_bytes(self) -> bytes:
        w = BinaryWriter()
        if self.obj_type == 1:
            assert self.parent_ref is not None
            w.fobj_ref(self.parent_ref)
            w.u32(len(self.component_refs))
            for cref in self.component_refs:
                w.fobj_ref(cref)
        if self.raw_fallback is not None:
            w.write_bytes(self.raw_fallback)
        else:
            PropertyTag.write_list(w, self.leading_byte, self.properties)
            w.write_bytes(self.trailing_bytes)
        return w.to_bytes()

    def get_prop(self, name: str) -> PropertyTag | None:
        for p in self.properties:
            if p.name == name:
                return p
        return None


@dataclass
class BlueprintFile:
    header_version: int
    save_version: int
    build_version: int
    dimensions: tuple[int, int, int]
    item_costs: list[tuple[str, str, int]]
    recipes: list[tuple[str, str]]
    extra_header_bytes: bytes  # SaveHeader / CustomVersions between recipes and first chunk
    headers: list[BlueprintObjectHeader]
    bodies: list[BlueprintObjectBody]

    @classmethod
    def from_bytes(cls, data: bytes) -> "BlueprintFile":
        r = BinaryReader(data)
        header_version = r.u32()
        save_version = r.u32()
        build_version = r.u32()
        dimensions = (r.u32(), r.u32(), r.u32())

        cost_count = r.u32()
        item_costs = [(r.fstr(), r.fstr(), r.u32()) for _ in range(cost_count)]

        recipe_count = r.u32()
        recipes = [(r.fstr(), r.fstr()) for _ in range(recipe_count)]

        magic_bytes = struct.pack("<I", CHUNK_MAGIC)
        chunk_start = data.find(magic_bytes, r.pos)
        if chunk_start == -1:
            raise ValueError("Could not find UE compressed chunk magic 0x9E2A83C1")
        extra_header_bytes = r.read_bytes(chunk_start - r.pos)

        # Decompress all chunks
        raw_parts: list[bytes] = []
        while r.remaining > 0:
            sig = r.u32()
            tag = r.u32()
            if sig != CHUNK_MAGIC or tag != ARCHIVE_TAG:
                raise ValueError(f"Invalid chunk header: sig={hex(sig)} tag={hex(tag)}")
            _max_chunk = r.u64()
            compressor = r.u8()
            if compressor != COMPRESSOR_ZLIB:
                raise ValueError(f"Unsupported compressor id {compressor}")
            comp_size = r.u64()
            _uncomp_size = r.u64()
            _comp_size2 = r.u64()
            _uncomp_size2 = r.u64()
            comp_data = r.read_bytes(comp_size)
            raw_parts.append(zlib.decompress(comp_data))

        raw = b"".join(raw_parts)
        rr = BinaryReader(raw)
        _total_rem = rr.u32()
        _hdr_bytes = rr.u32()
        obj_count = rr.u32()
        headers = [BlueprintObjectHeader.read(rr) for _ in range(obj_count)]

        _body_bytes = rr.u32()
        body_count = rr.u32()
        if body_count != obj_count:
            raise ValueError(f"Body count {body_count} != header count {obj_count}")
        bodies: list[BlueprintObjectBody] = []
        for i in range(body_count):
            bsize = rr.u32()
            bdata = rr.read_bytes(bsize)
            bodies.append(BlueprintObjectBody.read(bdata, headers[i].obj_type))

        return cls(
            header_version=header_version,
            save_version=save_version,
            build_version=build_version,
            dimensions=dimensions,
            item_costs=item_costs,
            recipes=recipes,
            extra_header_bytes=extra_header_bytes,
            headers=headers,
            bodies=bodies,
        )

    def to_raw_body(self) -> bytes:
        hdr_w = BinaryWriter()
        hdr_w.u32(len(self.headers))
        for h in self.headers:
            h.write(hdr_w)
        hdr_payload = hdr_w.to_bytes()

        body_w = BinaryWriter()
        body_w.u32(len(self.bodies))
        for b in self.bodies:
            bdata = b.to_bytes()
            body_w.u32(len(bdata))
            body_w.write_bytes(bdata)
        body_payload = body_w.to_bytes()

        inner_w = BinaryWriter()
        inner_w.u32(len(hdr_payload))
        inner_w.write_bytes(hdr_payload)
        inner_w.u32(len(body_payload))
        inner_w.write_bytes(body_payload)
        inner = inner_w.to_bytes()

        out_w = BinaryWriter()
        out_w.u32(len(inner))
        out_w.write_bytes(inner)
        return out_w.to_bytes()

    def to_bytes(self) -> bytes:
        w = BinaryWriter()
        w.u32(self.header_version)
        w.u32(self.save_version)
        w.u32(self.build_version)
        for d in self.dimensions:
            w.u32(d)

        w.u32(len(self.item_costs))
        for lvl, path, amt in self.item_costs:
            w.fstr(lvl)
            w.fstr(path)
            w.u32(amt)

        w.u32(len(self.recipes))
        for lvl, path in self.recipes:
            w.fstr(lvl)
            w.fstr(path)

        w.write_bytes(self.extra_header_bytes)

        raw = self.to_raw_body()
        for offset in range(0, len(raw), MAX_CHUNK_SIZE):
            chunk = raw[offset : offset + MAX_CHUNK_SIZE]
            comp = zlib.compress(chunk)
            w.u32(CHUNK_MAGIC)
            w.u32(ARCHIVE_TAG)
            w.u64(MAX_CHUNK_SIZE)
            w.u8(COMPRESSOR_ZLIB)
            w.u64(len(comp))
            w.u64(len(chunk))
            w.u64(len(comp))
            w.u64(len(chunk))
            w.write_bytes(comp)

        return w.to_bytes()
