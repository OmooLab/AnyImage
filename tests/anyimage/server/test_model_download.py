import hashlib
import io
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from urllib.request import Request

import pytest

from server import model_catalog, model_download as download


MODEL_SOURCES = (
    (False, "https://mirror.omoolab.xyz/models"),
    (True, "https://mirror.omoolab.com/models"),
)


def test_https_connection_bounds_connect_and_idle_read_time():
    connect_timeouts, read_timeouts = [], []

    def connect(connection):
        connect_timeouts.append(connection.timeout)
        connection.sock = SimpleNamespace(settimeout=read_timeouts.append)

    connection = download._ShortConnectHTTPSConnection("example.com")
    with patch.object(download.http.client.HTTPSConnection, "connect", new=connect):
        connection.connect()
    assert connect_timeouts == [10.0]
    assert read_timeouts == [60.0]
    assert connection.timeout is None


def test_reports_aggregated_bytes_speed_and_throttles_intermediate_updates():
    times = iter((0.0, 1.0, 1.1, 1.15))
    reports = []
    reporter = download.DownloadProgressReporter(
        lambda value, message, **args: reports.append((value, message, args)), "MoGe",
        use_mirror=False, clock=lambda: next(times),
    )
    reporter.report(25, 100)
    reporter.report(50, 100)
    reporter.report(100, 100)
    assert len(reports) == 2
    assert reports[0][0] == pytest.approx(0.275)
    assert reports[0][1:] == ("Downloading {item} {rate}", {"item": "MoGe", "rate": "25 B/s"})
    assert reports[-1][0] == pytest.approx(0.95)


@pytest.mark.parametrize("source, other", [
    ("mirror.omoolab.xyz", "mirror.omoolab.com"),
    ("mirror.omoolab.com", "mirror.omoolab.xyz"),
])
def test_redirects_stay_on_selected_https_host(source, other):
    request = Request(f"https://{source}/file")
    handler = download._ModelRedirectHandler()
    target = f"https://{source}/file?version=1"
    assert handler.redirect_request(request, None, 302, "", {}, target).full_url == target
    for url in (f"http://{source}/file", f"https://{source}.example.org/file", f"https://{other}/file"):
        assert handler.redirect_request(request, None, 302, "", {}, url) is None


@pytest.mark.parametrize("failure", (None, "size", "checksum", "cancel"))
def test_atomic_file_download_verifies_bytes_and_removes_partial_file(tmp_path, failure):
    content = b"model bytes"
    destination = tmp_path / "model.onnx"
    destination.write_bytes(b"previous")
    checksum = hashlib.sha256(content).hexdigest()
    size = len(content)
    if failure == "size":
        size += 1
    if failure == "checksum":
        checksum = "invalid"

    def cancel():
        if failure == "cancel":
            raise RuntimeError("Cancelled")

    with io.BytesIO(content) as response:
        if failure:
            with pytest.raises(RuntimeError):
                download.save_verified_file(response, destination, size, checksum, cancel_check=cancel)
        else:
            download.save_verified_file(response, destination, size, checksum, cancel_check=cancel)
    assert destination.read_bytes() == (b"previous" if failure else content)
    assert not destination.with_suffix(".onnx.part").exists()


@pytest.mark.parametrize("key", model_catalog.DOWNLOADABLE_MODELS)
@pytest.mark.parametrize("use_mirror, endpoint", MODEL_SOURCES)
def test_downloads_every_model_file_from_omoolab(tmp_path, monkeypatch, key, use_mirror, endpoint):
    monkeypatch.setenv("HF_ENDPOINT", "https://hf.example")
    model = model_catalog.get_downloadable_model(key)
    content = b"valid model"
    digest = hashlib.sha256(content).hexdigest()
    model = replace(model, files=tuple((name, len(content), digest) for name, _, _ in model.files))
    progress = Mock()
    with patch.object(download._download_opener, "open", side_effect=lambda request: io.BytesIO(content)) as fetch:
        download.download_model(model, tmp_path, progress, Mock(), use_mirror=use_mirror)
    assert [call.args[0].full_url for call in fetch.call_args_list] == [
        f"{endpoint}/{model.directory_name}/{name}" for name, _, _ in model.files
    ]
    message = "Downloading {item} (mirror)" if use_mirror else "Downloading {item}"
    start, *updates, ready = progress.call_args_list
    assert start == call(0.05, message, item=model.label)
    assert updates
    for update in updates:
        assert update.args[1] == message + (" {rate}" if "rate" in update.kwargs else "")
    for name, _, _ in model.files:
        assert (tmp_path / name).read_bytes() == content
    assert ready == call(0.95, "{model} ready", model=model.label)


@pytest.mark.parametrize("use_mirror, endpoint", MODEL_SOURCES)
def test_download_failure_does_not_retry_another_source(tmp_path, use_mirror, endpoint):
    model = replace(model_catalog.MOGE2_VITS_NORMAL, files=(("onnx/model name.onnx", 1, "unused"),))
    with (
        patch.object(download._download_opener, "open", side_effect=OSError("Unavailable")) as fetch,
        pytest.raises(OSError, match="Unavailable"),
    ):
        download.download_model(model, tmp_path, Mock(), Mock(), use_mirror=use_mirror)
    fetch.assert_called_once()
    assert fetch.call_args.args[0].full_url == f"{endpoint}/moge-2-vits-normal-onnx/onnx/model%20name.onnx"


def test_cancel_stops_download_before_request(tmp_path):
    cancel = Mock(side_effect=RuntimeError("Cancelled"))
    with patch.object(download._download_opener, "open") as fetch, pytest.raises(RuntimeError, match="Cancelled"):
        download.download_model(model_catalog.BEN3, tmp_path, Mock(), cancel, use_mirror=False)
    fetch.assert_not_called()
