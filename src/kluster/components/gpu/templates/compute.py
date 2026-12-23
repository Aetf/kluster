# The image that runs this carries onnx and ONNX Runtime, and this
# repository's environment does not, so neither resolves for the checker.
# pyright: reportMissingImports=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""The GPU canary's `compute` container (`kluster.components.gpu.canary`): it multiplies two matrices on the GPU.

It passes when ONNX Runtime runs a model of one matrix product on OpenVINO's
`GPU` and the product is right. It imports nothing of `kluster`: the image
that runs it holds none of this repository's code.

**ONNX Runtime told to use a GPU it does not find runs the model on the CPU,
gets the product right and reports no error**, so the program refuses the CPU
three ways:

-   `session.disable_cpu_ep_fallback` refuses a session any part of which the
    CPU would run. It is what fails the run without a GPU, and after a GPU
    that refused the model.
-   `enable_fallback=False` has a GPU that fails to compile or to run the
    model end the run with its own error. Left on, ONNX Runtime tries again on
    the CPU, and the error that ends the run is the option's above, about the
    second try's configuration.
-   The provider each part of the model was assigned to is read back once it
    has run, and is OpenVINO's alone. ONNX Runtime accepts an option whose
    name it does not know, so a release that renames the first would drop it
    in silence. The reading is itself refused where the option that records
    the assignment is not set, so a release that renames that one fails the
    run too.
"""

from __future__ import annotations

import sys

import numpy as np
import onnxruntime as ort
from onnx import TensorProto, helper

PROVIDER = 'OpenVINOExecutionProvider'

#: The side of both matrices, and so every element of their product: each is
#: all ones.
SIDE = 256


def _model() -> bytes:
    square = [SIDE, SIDE]
    graph = helper.make_graph(
        [helper.make_node('MatMul', ['a', 'b'], ['product'])],
        'canary',
        [helper.make_tensor_value_info(name, TensorProto.FLOAT, square) for name in ('a', 'b')],
        [helper.make_tensor_value_info('product', TensorProto.FLOAT, square)],
    )
    # The versions are stated: the newest that onnx writes can be ahead of
    # those the ONNX Runtime beside it reads.
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 17)], ir_version=8)
    return model.SerializeToString()


def _failure() -> str | None:
    """What kept the GPU from multiplying the matrices, and `None` where it did."""
    options = ort.SessionOptions()
    options.add_session_config_entry('session.disable_cpu_ep_fallback', '1')
    options.add_session_config_entry('session.record_ep_graph_assignment_info', '1')
    ones = np.ones((SIDE, SIDE), dtype=np.float32)
    try:
        session = ort.InferenceSession(
            _model(), options, providers=[(PROVIDER, {'device_type': 'GPU'})], enable_fallback=False
        )
        (product,) = session.run(None, {'a': ones, 'b': ones})
        ran_on = sorted({part.ep_name for part in session.get_provider_graph_assignment_info()})
    except Exception as error:  # noqa: BLE001 -- ONNX Runtime's errors share no base of their own, and each is the answer
        return f'ONNX Runtime could not multiply on the GPU: {error}'
    if ran_on != [PROVIDER]:
        return f'ONNX Runtime multiplied on {ran_on}, not on the GPU'
    if not np.allclose(product, SIDE):
        return f'the GPU multiplied wrong: every element is {SIDE}, and it gave {product.min()} to {product.max()}'
    return None


def main() -> int:
    failure = _failure()
    if failure is not None:
        print(f'gpu-canary: FAILED — {failure}')
        return 1
    print('gpu-canary: ok — multiplied two matrices on the GPU')
    return 0


if __name__ == '__main__':
    sys.exit(main())
