#!/usr/bin/env python3
"""Inspect the LX04 firmware 1763530915 VPM wake graph without loading it."""

import argparse
import hashlib
import json
import struct
from pathlib import Path


# libvpm.so's ARM loader passes the payload at file offset 0x30 to 0x8fe90.
PAYLOAD_OFFSET = 0x30
NODES_OFFSET = 0x4C
NODE = struct.Struct("<BHHHH")


def parse_graph(data):
    if len(data) < NODES_OFFSET or data[:8] != bytes.fromhex("fc15660707000000"):
        raise ValueError("unrecognized wake graph header")
    payload_size, = struct.unpack_from("<I", data, 0x2C)
    node_count, = struct.unpack_from("<I", data, 0x3C)
    end = PAYLOAD_OFFSET + payload_size
    if not NODES_OFFSET <= end <= len(data):
        raise ValueError("invalid payload size")
    if not 0 < node_count <= (end - NODES_OFFSET) // NODE.size:
        raise ValueError("invalid node count")

    nodes = []
    offset = NODES_OFFSET
    for index in range(node_count):
        if offset + NODE.size > end:
            raise ValueError(f"truncated header for node {index}")
        tag, flags, metadata, value, edge_count = NODE.unpack_from(data, offset)
        next_offset = offset + NODE.size + 4 * edge_count
        if next_offset > end:
            raise ValueError(f"truncated edges for node {index}")
        successors = struct.unpack_from(f"<{edge_count}I", data, offset + NODE.size)
        if any(target >= node_count for target in successors):
            raise ValueError(f"invalid successor for node {index}")
        nodes.append({
            "index": index, "offset": offset, "tag": tag, "flags": flags,
            "metadata": metadata, "value": value, "successors": successors,
        })
        offset = next_offset
    if offset != end:
        raise ValueError("node records do not consume the full payload")
    return {
        "payload_size": payload_size,
        "payload_sha256": hashlib.sha256(data[PAYLOAD_OFFSET:end]).hexdigest(),
        "node_count": node_count,
        "edge_count": sum(len(node["successors"]) for node in nodes),
        "nodes": nodes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    args = parser.parse_args()
    try:
        graph = parse_graph(args.graph.read_bytes())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(graph, indent=2))


if __name__ == "__main__":
    main()
