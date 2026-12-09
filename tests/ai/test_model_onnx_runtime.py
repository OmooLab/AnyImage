import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from server.models import onnx_runtime


CPU = "CPUExecutionProvider"
CUDA = "CUDAExecutionProvider"
COREML = "CoreMLExecutionProvider"
DML = "DmlExecutionProvider"


class FakeSession:
    def __init__(self, providers):
        self.get_providers = Mock(return_value=providers)
        self.run = Mock(return_value=["prediction"])


@pytest.mark.parametrize("device,available,options,providers", [
    ("cuda", [CUDA, CPU], None, [(CUDA, {"arena_extend_strategy": "kSameAsRequested"})]),
    ("auto", [CPU, COREML], None, [COREML, CPU]),
    ("coreml", [COREML, CPU], None, [COREML, CPU]),
    ("coreml", [COREML, CPU], {"RequireStaticInputShapes": "1"},
     [(COREML, {"RequireStaticInputShapes": "1"}), CPU]),
    ("directml", [DML], None, [DML]),
    ("auto", [CPU, DML], None, [DML, CPU]),
])
def test_session_configuration(monkeypatch, device, available, options, providers):
    settings = SimpleNamespace(enable_mem_pattern=True, execution_mode="parallel")
    runtime = SimpleNamespace(
        get_available_providers=lambda: available,
        InferenceSession=Mock(return_value=FakeSession(available)),
        SessionOptions=lambda: settings,
        ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    onnx_runtime.create_session("model.onnx", device, coreml_options=options)
    call = runtime.InferenceSession.call_args
    assert call.args == ("model.onnx",)
    assert call.kwargs["providers"] == providers
    if DML in available:
        assert call.kwargs["sess_options"] is settings
        assert not settings.enable_mem_pattern
        assert settings.execution_mode == "sequential"


@pytest.mark.parametrize("device,provider", [("cuda", CUDA), ("coreml", COREML)])
def test_explicit_unavailable_provider_fails(device, provider):
    with pytest.raises(RuntimeError, match=f"{provider}.*not available"):
        onnx_runtime.select_providers(device, [CPU, DML])


@pytest.mark.parametrize("provider,release", [(CUDA, True), (CUDA, False), (DML, True)])
def test_shrink_memory_arena_only_on_final_cuda_run(monkeypatch, provider, release):
    options = Mock()
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(RunOptions=lambda: options))
    session = FakeSession([provider, CPU])
    result = onnx_runtime.run_session(session, ["output"], {"input": 1}, release_memory=release)
    assert result == ["prediction"]
    if provider == CUDA and release:
        assert session.run.call_args.kwargs["run_options"] is options
        options.add_run_config_entry.assert_called_once_with("memory.enable_memory_arena_shrinkage", "gpu:0")
    else:
        assert session.run.call_args.kwargs.get("run_options") is None


@pytest.mark.parametrize("action,stage", [("load", "loading"), ("run", "execution")])
@pytest.mark.parametrize("error", [
    RuntimeError("failed to allocate memory"), RuntimeError("out of memory"),
    UnicodeDecodeError("utf-8", bytes([201]), 0, 1, "invalid"), RuntimeError("invalid graph"),
])
def test_provider_failures_preserve_cause(monkeypatch, action, stage, error):
    runtime = SimpleNamespace(get_available_providers=lambda: [CPU], InferenceSession=Mock(side_effect=error))
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    session = FakeSession([CPU])
    session.run.side_effect = error
    if isinstance(error, UnicodeDecodeError):
        message = f"could not report why model {stage} failed.*may be exhausted"
    elif "memory" in str(error):
        message = f"{action} ONNX model because GPU or system memory was exhausted"
    else:
        message = f"Unable to {action} ONNX model: {error}"
    with pytest.raises(RuntimeError, match=message) as raised:
        if action == "load":
            onnx_runtime.create_session("model.onnx", "cpu")
        else:
            onnx_runtime.run_session(session, ["output"], {"input": 1})
    assert raised.value.__cause__ is error


def test_explicit_device_disables_installed_runtime_creation_and_execution_fallback():
    import onnxruntime

    calls = []

    class ProbeSession(onnxruntime.InferenceSession):
        def _create_inference_session(self, providers, provider_options, disabled_optimizers=None):
            calls.append(providers)
            self._fallback_providers = ["CPUExecutionProvider"]
            if providers[0] != "CPUExecutionProvider":
                raise RuntimeError("accelerator initialization failed")
            self._providers = providers

    with patch.object(onnxruntime, "get_available_providers", return_value=["CUDAExecutionProvider", "CPUExecutionProvider"]), patch.object(onnxruntime, "InferenceSession", ProbeSession):
        with pytest.raises(RuntimeError, match="accelerator initialization failed"):
            onnx_runtime.create_session("unused.onnx", "cuda")
        assert len(calls) == 1
        cpu = onnx_runtime.create_session("unused.onnx", "cpu")
        assert cpu._enable_fallback is False
        automatic = onnx_runtime.create_session("unused.onnx", "auto")
        assert automatic.get_providers() == ["CPUExecutionProvider"]


def test_explicit_device_rejects_session_without_requested_provider():
    import onnxruntime

    with patch.object(onnxruntime, "get_available_providers", return_value=["CUDAExecutionProvider", "CPUExecutionProvider"]), patch.object(onnxruntime, "InferenceSession", return_value=FakeSession(["CPUExecutionProvider"])):
        with pytest.raises(RuntimeError, match="CUDAExecutionProvider could not be initialized"):
            onnx_runtime.create_session("unused.onnx", "cuda")
