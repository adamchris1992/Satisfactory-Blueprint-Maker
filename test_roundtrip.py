"""Round-trip verification test for .sbp and .sbpcfg parser/serializer."""

import zlib
from pathlib import Path
from sbp_format import BlueprintConfig, BlueprintFile, CHUNK_MAGIC
import struct


def test_roundtrip() -> None:
    samples_dir = Path(__file__).parent / "Machine_ref"
    sbp_path = samples_dir / "Smelter_ref.sbp"
    cfg_path = samples_dir / "Smelter_ref.sbpcfg"

    # 1. Test .sbpcfg byte-for-byte round-trip
    orig_cfg = cfg_path.read_bytes()
    parsed_cfg = BlueprintConfig.from_bytes(orig_cfg)
    ser_cfg = parsed_cfg.to_bytes()
    assert ser_cfg == orig_cfg, f"sbpcfg mismatch: {len(ser_cfg)} != {len(orig_cfg)}"
    print(f"[PASS] .sbpcfg exact byte-for-byte round-trip ({len(orig_cfg)} bytes)")

    # 2. Test .sbp parse -> serialize -> re-parse and decompressed payload byte-for-byte match
    orig_sbp = sbp_path.read_bytes()
    parsed_sbp = BlueprintFile.from_bytes(orig_sbp)

    # Check if any object fell back to raw_fallback
    fallbacks = [
        (i, parsed_sbp.headers[i].type_path)
        for i, b in enumerate(parsed_sbp.bodies)
        if b.raw_fallback is not None
    ]
    print(f"Parsed {len(parsed_sbp.headers)} objects, property fallbacks: {len(fallbacks)}")
    for idx, tp in fallbacks:
        print(f"  fallback[{idx}]: {tp}")

    # Extract original decompressed payload for byte-for-byte comparison
    chunk_start = orig_sbp.find(struct.pack("<I", CHUNK_MAGIC))
    orig_raw = zlib.decompress(orig_sbp[chunk_start + 49 :])
    ser_raw = parsed_sbp.to_raw_body()
    assert ser_raw == orig_raw, f"Decompressed body mismatch: {len(ser_raw)} != {len(orig_raw)}"
    print(f"[PASS] .sbp decompressed body exact byte-for-byte round-trip ({len(orig_raw)} bytes)")

    # Serialize full .sbp and re-parse
    ser_sbp = parsed_sbp.to_bytes()
    reparsed_sbp = BlueprintFile.from_bytes(ser_sbp)
    assert reparsed_sbp.to_raw_body() == orig_raw
    assert reparsed_sbp.header_version == parsed_sbp.header_version
    assert reparsed_sbp.save_version == parsed_sbp.save_version
    assert reparsed_sbp.build_version == parsed_sbp.build_version
    assert reparsed_sbp.dimensions == parsed_sbp.dimensions
    assert reparsed_sbp.item_costs == parsed_sbp.item_costs
    assert reparsed_sbp.recipes == parsed_sbp.recipes
    print(
        f"[PASS] .sbp full binary round-trip & re-parse "
        f"(orig={len(orig_sbp)}B, ser={len(ser_sbp)}B)"
    )


if __name__ == "__main__":
    test_roundtrip()
