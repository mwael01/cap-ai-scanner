"""Build small ONNX graph recipes from the pinned decoder, without shipping weights."""

import base64
import json
from hashlib import sha256
from pathlib import Path

import onnx
from onnx import TensorProto, helper


def build_decoder(raw: bytes, dest: Path) -> None:
    model = onnx.load_model_from_string(raw)
    graph = model.graph
    # Image-dependent attention keys and values do not change between tokens.
    projections = [n for n in graph.node if "encoder_hidden_states" in n.input]
    assert len(projections) == 12 and all(n.op_type == "MatMul" for n in projections)
    weights = {n.input[1] for n in projections}
    image = next(i for i in graph.input if i.name == "encoder_hidden_states")
    cache = [
        helper.make_tensor_value_info(
            n.output[0],
            TensorProto.FLOAT,
            ["batch_size", "encoder_sequence_length", 256],
        )
        for n in projections
    ]
    pre = helper.make_model(
        helper.make_graph(
            projections,
            "cross_attention",
            [image],
            cache,
            initializer=[i for i in graph.initializer if i.name in weights],
        ),
        opset_imports=model.opset_import,
        ir_version=model.ir_version,
    )
    graph.input.remove(image)
    graph.input.extend(cache)
    for n in projections:
        graph.node.remove(n)
    for tensor in list(graph.initializer):
        if tensor.name in weights:
            graph.initializer.remove(tensor)
    # Only the last position contributes to the greedy next-token decision.
    head = graph.node[-1]
    assert head.name == "/decoder/output_projection/MatMul"
    graph.initializer.append(
        helper.make_tensor("last_position", TensorProto.INT64, [1], [-1])
    )
    graph.node.insert(
        len(graph.node) - 1,
        helper.make_node(
            "Gather", [head.input[0], "last_position"], ["last_hidden"], axis=1
        ),
    )
    head.input[0] = "last_hidden"
    graph.output[0].type.tensor_type.shape.dim[1].dim_value = 1

    plan = {
        "source": sha256(raw).hexdigest(),
        "pre": recipe(raw, pre),
        "step": recipe(raw, model),
    }
    (dest / "decoder-plan.json").write_text(json.dumps(plan))


def recipe(raw: bytes, part: onnx.ModelProto) -> dict:
    onnx.checker.check_model(part)
    data = part.SerializeToString()
    chunks = []
    cursor = source = 0
    for tensor in part.graph.initializer:
        if len(tensor.raw_data) < 8192:
            continue
        block = tensor.SerializeToString()
        pos = data.index(block, cursor)
        src = raw.index(block, source)
        chunks.append([base64.b64encode(data[cursor:pos]).decode(), src, len(block)])
        cursor = pos + len(block)
        source = src + len(block)
    chunks.append([base64.b64encode(data[cursor:]).decode(), 0, 0])
    return {"sha256": sha256(data).hexdigest(), "chunks": chunks}


def build_encoder(raw: bytes, dest: Path) -> None:
    model = onnx.load_model_from_string(raw)
    g = model.graph
    model.opset_import.append(helper.make_opsetid("com.microsoft", 1))
    # Keep every patch and combine Q/K/V inside the runtime's CPU attention kernel.
    for layer in range(12):
        prefix = f"/encoder/layer.{layer}/attention/attention/"
        nodes = {n.name: n for n in g.node}
        first = nodes[prefix + "Shape"]
        last = nodes[prefix + "Reshape_3"]
        start = list(g.node).index(first)
        end = list(g.node).index(last)
        assert not any(
            n.name.startswith("/encoder/") and not n.name.startswith(prefix)
            for n in g.node[start : end + 1]
        )
        weights = []
        biases = []
        for key in ["query", "key", "value"]:
            weights.append(nodes[prefix + key + "/MatMul"].input[1])
            biases.append(nodes[prefix + key + "/Add"].input[0])
        fused = [
            helper.make_node("Concat", weights, [prefix + "weights"], axis=1),
            helper.make_node("Concat", biases, [prefix + "bias"], axis=0),
            helper.make_node(
                "Attention",
                [first.input[0], prefix + "weights", prefix + "bias"],
                [last.output[0]],
                num_heads=6,
                domain="com.microsoft",
            ),
        ]
        del g.node[start : end + 1]
        for n in reversed(fused):
            g.node.insert(start, n)
    plan = {"source": sha256(raw).hexdigest(), "encoder": recipe(raw, model)}
    (dest / "encoder-plan.json").write_text(json.dumps(plan))
