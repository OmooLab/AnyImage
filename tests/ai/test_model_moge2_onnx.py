from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest

from server.models import onnx_moge2


def test_coreml_session_requires_static_input_partitions():
    with patch.object(onnx_moge2, "create_runtime_session") as create:
        onnx_moge2.create_session("moge-model", "coreml")
    create.assert_called_once_with(
        Path("moge-model/model.onnx"), "coreml", coreml_options={"RequireStaticInputShapes": "1"},
    )


@pytest.mark.parametrize("scale_name", ["scale", "metric_scale"])
def test_dynamic_token_input_and_scale_name(scale_name):
    names = ["points", "normal", "mask", scale_name]
    session = Mock()
    session.get_outputs.return_value = [SimpleNamespace(name=name) for name in names]
    scale = np.ones(1, np.float32)
    values = [object(), object(), object(), scale]
    image = np.zeros((8, 12, 3), np.float32)
    with (
        patch.object(onnx_moge2, "run_session", return_value=values) as run,
        patch.object(onnx_moge2, "postprocess") as postprocess,
    ):
        result = onnx_moge2.infer(session, image, resolution_level=9)

    assert result is postprocess.return_value
    assert postprocess.call_args.args[0]["metric_scale"] is scale
    model, outputs, inputs = run.call_args.args
    assert model is session
    assert outputs == names
    assert inputs["image"].shape == (1, 3, 8, 12)
    assert inputs["num_tokens"].dtype == np.int64
    assert inputs["num_tokens"] == 3600
