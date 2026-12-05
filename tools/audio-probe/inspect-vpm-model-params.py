import argparse
import hashlib
import json
import math
from pathlib import Path
import struct


ARRAY_TYPES = {0: ("float32", 4), 3: ("uint8", 1), 4: ("int32", 4),
               5: ("int8", 1), 6: ("int64", 8)}


def read_arrays(data):
    cursor = 0

    def read(fmt):
        nonlocal cursor
        result = struct.unpack_from("<" + fmt, data, cursor)
        cursor += struct.calcsize("<" + fmt)
        return result

    magic, reserved, count = read("QQQ")
    if magic != 0x112 or reserved != 0 or not 1 <= count <= 4096:
        raise ValueError("Unexpected MXNet array-list header")
    arrays = []
    for _ in range(count):
        version, rank = read("II")
        if version != 0xF993FAC8 or not 1 <= rank <= 8:
            raise ValueError("Expected a dense MXNet v1 array")
        shape = read("q" * rank)
        device, device_id, kind = read("iii")
        if device != 1 or device_id != 0 or min(shape) <= 0:
            raise ValueError("Unexpected device or shape")
        dtype, width = ARRAY_TYPES[kind]
        size = math.prod(shape) * width
        if cursor + size > len(data):
            raise ValueError("Truncated array")
        arrays.append({"shape": shape, "dtype": dtype, "bytes": size, "offset": cursor})
        cursor += size

    names_count, = read("Q")
    if names_count != count:
        raise ValueError("Array and name counts differ")
    named = {}
    for array in arrays:
        size, = read("Q")
        name = data[cursor:cursor + size].decode("ascii").split(":", 1)[-1]
        cursor += size
        if name in named:
            raise ValueError(f"Duplicate parameter {name}")
        named[name] = array
    if cursor != len(data):
        raise ValueError(f"Unexpected trailing bytes: {len(data) - cursor}")
    return named


def main():
    cli = argparse.ArgumentParser(description="Check local OEM dense V1 tensor metadata against its graph.")
    cli.add_argument("parameters", type=Path)
    cli.add_argument("graph", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    data = args.parameters.read_bytes()
    named = read_arrays(data)
    graph_raw = args.graph.read_bytes()
    graph = json.loads(graph_raw)
    operators = [n for n in graph["nodes"] if n["op"] in ("QuantiTemporalConvolution", "QuantiFullyConnected")]
    missing = set(named) - {n["name"] for n in graph["nodes"]}
    if missing:
        raise ValueError(f"Model graph does not contain the parameters: {sorted(missing)}")
    layers = {name: [dict(name=k, **v) for k, v in named.items() if k.startswith(name + "_")]
              for name in ("quantifullyconnected3", "quantifullyconnected4")}
    penultimate = named["quantifullyconnected3_weight"]
    output = named["quantifullyconnected4_weight"]
    if penultimate["shape"] != (256, 256) or output["shape"] != (8, 256):
        raise ValueError("Unexpected classifier geometry")
    if output["dtype"] != "int8":
        raise ValueError("Expected a signed int8 classifier")
    coefficients = struct.unpack_from("<2048b", data, output["offset"])
    first_weights = [weight for i, weight in enumerate(coefficients) if i % 256 < 64]
    late_weights = [weight for i, weight in enumerate(coefficients) if i % 256 >= 64]
    nonzero_columns = {i % 256 for i, weight in enumerate(coefficients) if weight}
    total_weight_mass = sum(map(abs, first_weights + late_weights))
    if not total_weight_mass:
        raise ValueError("Classifier weights are all zero")
    result = {"parameters_sha256": hashlib.sha256(data).hexdigest(),
              "graph_sha256": hashlib.sha256(graph_raw).hexdigest(),
              "parameter_count": len(named),
              "operators": [{"name": n["name"], "op": n["op"]}
                            for n in graph["nodes"] if n["op"] != "null"],
              "layers": layers,
              "classifier_column_audit": {
                  "nonzero_columns_0_63": len(nonzero_columns & set(range(64))),
                  "nonzero_columns_64_255": len(nonzero_columns - set(range(64))),
                  "nonzero_weights_64_255": sum(weight != 0 for weight in late_weights),
                  "l1_weight_mass_fraction_columns_64_255": sum(map(abs, late_weights)) / total_weight_mass,
              },
              "arrays": named}
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Read all {len(named)} named arrays, {len(data)} bytes, without trailing bytes.")
    print(f"Penultimate: {penultimate['shape']} {penultimate['dtype']}; head: {output['shape']} {output['dtype']}.")
    print(f"Quantized convolution and fully connected operators: {len(operators)}.")


if __name__ == "__main__":
    main()
