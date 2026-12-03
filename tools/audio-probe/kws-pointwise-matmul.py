"""Test an equivalent pointwise implementation for the pinned LX04 KWS encoder."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import helper, numpy_helper

SOURCE_SHA256 = "408bbd740838c42d5bf6d1c5b80b3c88b616c7860b92d980328b5b068c76ae48"
TARGETS = {"/pointwise_conv1/Conv", "/pointwise_conv2/Conv"}
ATTRIBUTES = {
    "dilations": [1, 1], "group": 1, "kernel_shape": [1, 1],
    "pads": [0, 0, 0, 0], "strides": [1, 1],
}


def rewrite(model):
    graph = model.graph
    parameters = {entry.name: entry for entry in graph.initializer}
    remaining = TARGETS.copy()
    nodes = []
    for node in graph.node:
        if node.name not in TARGETS:
            nodes.append(node)
            continue
        remaining.remove(node.name)
        if node.op_type != "Conv" or node.domain or len(node.input) != 3 or len(node.output) != 1:
            raise ValueError(f"Unexpected node schema for {node.name}")
        attributes = {a.name: helper.get_attribute_value(a) for a in node.attribute}
        if attributes != ATTRIBUTES:
            raise ValueError(f"Unexpected convolution attributes for {node.name}")
        data, weight_name, bias_name = node.input
        weight = numpy_helper.to_array(parameters[weight_name])
        bias = numpy_helper.to_array(parameters[bias_name])
        channels_out, channels_in, height, width = weight.shape
        if (height, width) != (1, 1) or bias.shape != (channels_out,):
            raise ValueError(f"Unexpected parameter shapes for {node.name}")

        base = f"lx04_matmul{node.name}"
        for name, values in (
            ("weight", weight.reshape(channels_out, channels_in)),
            ("bias", bias.reshape(channels_out, 1)),
            ("flat_shape", np.array([0, channels_in, -1], dtype=np.int64)),
            ("spatial_axes", np.array([2, 3], dtype=np.int64)),
            ("output_prefix", np.array([0, channels_out], dtype=np.int64)),
        ):
            graph.initializer.append(numpy_helper.from_array(values, f"{base}/{name}"))
        nodes.extend([
            helper.make_node("Reshape", [data, f"{base}/flat_shape"], [f"{base}/flat"]),
            helper.make_node("MatMul", [f"{base}/weight", f"{base}/flat"], [f"{base}/product"]),
            helper.make_node("Add", [f"{base}/product", f"{base}/bias"], [f"{base}/biased"]),
            helper.make_node("Shape", [data], [f"{base}/input_shape"]),
            helper.make_node("Gather", [f"{base}/input_shape", f"{base}/spatial_axes"],
                             [f"{base}/spatial_dims"], axis=0),
            helper.make_node("Concat", [f"{base}/output_prefix", f"{base}/spatial_dims"],
                             [f"{base}/output_shape"], axis=0),
            helper.make_node("Reshape", [f"{base}/biased", f"{base}/output_shape"], list(node.output)),
        ])
    if remaining:
        raise ValueError(f"Target nodes missing: {sorted(remaining)}")
    del graph.node[:]
    graph.node.extend(nodes)
    used = {name for node in graph.node for name in node.input}
    unused_replaced = {name for name in parameters if name not in used and ".pointwise_conv" in name}
    for index in reversed(range(len(graph.initializer))):
        if graph.initializer[index].name in unused_replaced:
            del graph.initializer[index]
    onnx.checker.check_model(model, full_check=True)


def verify(reference, candidate):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    sessions = [ort.InferenceSession(str(path), sess_options=options,
                                    providers=["CPUExecutionProvider"])
                for path in (reference, candidate)]
    inputs = sessions[0].get_inputs()
    output_names = [out.name for out in sessions[0].get_outputs()]
    if [item.name for item in inputs] != [item.name for item in sessions[1].get_inputs()]:
        raise ValueError("Encoder input names changed")
    if output_names != [out.name for out in sessions[1].get_outputs()]:
        raise ValueError("Encoder output names changed")
    if output_names != ["encoder_out"] + ["new_" + item.name for item in inputs[1:]]:
        raise ValueError("Encoder streaming state order changed")

    rng = np.random.default_rng(42)
    measurements = []
    for batch in (1, 2):
        initial_states = {
            item.name: np.zeros([batch if axis == "N" else axis for axis in item.shape],
                                dtype=np.int64 if item.type == "tensor(int64)" else np.float32)
            for item in inputs[1:]
        }
        states = [initial_states.copy(), initial_states.copy()]
        for chunk in range(8):
            features = rng.normal(-3.0, 2.0, (batch, 45, 80)).astype(np.float32)
            outputs = [session.run(None, {"x": features, **state})
                       for session, state in zip(sessions, states)]
            for i, (left, right) in enumerate(zip(*outputs)):
                if left.shape != right.shape or left.dtype != right.dtype:
                    raise ValueError(f"Changed output schema: {output_names[i]}")
                if np.issubdtype(left.dtype, np.integer):
                    np.testing.assert_array_equal(left, right)
                else:
                    if not np.isfinite(left).all() or not np.isfinite(right).all():
                        raise ValueError(f"Non-finite output: {output_names[i]}")
                    difference = (left.astype(np.float64) - right).ravel()
                    rms = np.sqrt(np.mean(np.square(difference)))
                    scale = max(1.0, np.sqrt(np.mean(np.square(left.astype(np.float64)))))
                    measurements.append({"batch": batch, "chunk": chunk + 1,
                                         "output": output_names[i],
                                         "max_abs_error": float(np.max(np.abs(difference))),
                                         "normalized_rmse": float(rms / scale)})
            states = [{item.name: value for item, value in zip(inputs[1:], output[1:])}
                      for output in outputs]
    return {"float_tensor_comparisons": len(measurements), "batch_sizes": [1, 2],
            "chunks_per_batch": 8, "integer_states_exact": True,
            "max_abs_error": max(measurements, key=lambda item: item["max_abs_error"]),
            "max_normalized_rmse": max(measurements, key=lambda item: item["normalized_rmse"]),
            "encoder_out_max_abs_error": max((item for item in measurements
                                               if item["output"] == "encoder_out"),
                                              key=lambda item: item["max_abs_error"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.candidate.resolve() == args.reference.resolve():
        parser.error("The candidate must have a separate path")
    if hashlib.sha256(args.reference.read_bytes()).hexdigest() != SOURCE_SHA256:
        parser.error("Expected the pinned INT8 chunk-16 encoder")
    model = onnx.load(args.reference)
    rewrite(model)
    onnx.save(model, args.candidate)
    print(json.dumps(verify(args.reference, args.candidate), indent=2))


if __name__ == "__main__":
    main()
