import hashlib
import http.client
import time
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

MODEL_ENDPOINT = "https://mirror.omoolab.xyz/models"
MODEL_MIRROR_ENDPOINT = "https://mirror.omoolab.com/models"
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 60.0
DOWNLOAD_CHUNK_SIZE = 256 * 1024


class _ShortConnectHTTPSConnection(http.client.HTTPSConnection):
    """Bound connection and idle reads without limiting total download time."""

    def connect(self):
        try:
            self.timeout = CONNECT_TIMEOUT
            super().connect()
        finally:
            self.timeout = None
        self.sock.settimeout(READ_TIMEOUT)


class _ShortConnectHTTPSHandler(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_ShortConnectHTTPSConnection, request)


class _ModelRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != urlsplit(req.full_url).netloc:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_download_opener = build_opener(ProxyHandler(), _ShortConnectHTTPSHandler(), _ModelRedirectHandler())


class DownloadProgressReporter:
    def __init__(self, progress_callback, label, *, use_mirror, clock=time.monotonic):
        self.progress_callback = progress_callback
        self.label = label
        self.message = "Downloading {item} (mirror)" if use_mirror else "Downloading {item}"
        self.clock = clock
        self.progress = 0.05
        self.last_write_time = 0.0
        self.started_at = clock()

    def report(self, current, total):
        if not total or current <= 0:
            return
        factor = min(current / total, 1.0)
        progress = 0.05 + factor * 0.90
        now = self.clock()
        if progress <= self.progress or (
            now - self.last_write_time < 0.20 and factor < 1.0
        ):
            return
        self.progress = progress
        self.last_write_time = now
        elapsed = now - self.started_at
        message = self.message
        args = {"item": self.label}
        if elapsed > 0:
            message += " {rate}"
            args["rate"] = format_rate(current / elapsed)
        self.progress_callback(progress, message, **args)


def download_model(model, model_dir, progress, cancel_check, *, use_mirror):
    """Download and verify all files from the selected OmooLab endpoint."""
    endpoint = MODEL_MIRROR_ENDPOINT if use_mirror else MODEL_ENDPOINT
    model_dir = Path(model_dir)
    total_size = sum(size for _, size, _ in model.files)
    downloaded = 0
    reporter = DownloadProgressReporter(progress, model.label, use_mirror=use_mirror)

    def on_chunk(count):
        nonlocal downloaded
        downloaded += count
        reporter.report(downloaded, total_size)

    progress(0.05, reporter.message, item=model.label)
    for path, size, checksum in model.files:
        cancel_check()
        url = f"{endpoint}/{quote(model.directory_name)}/{quote(path)}"
        request = Request(url, headers={"User-Agent": "AnyImage"})
        with _download_opener.open(request) as response:
            save_verified_file(response, model_dir / path, size, checksum, on_chunk, cancel_check)
    progress(0.95, "{model} ready", model=model.label)


def save_verified_file(
    response, destination, expected_size, expected_checksum,
    progress=None, cancel_check=None, *, chunk_size=DOWNLOAD_CHUNK_SIZE,
):
    """Stream a model to disk and publish it only after size and checksum match."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.part")
    try:
        checksum = hashlib.sha256()
        downloaded = 0
        with temporary.open("wb") as output:
            while True:
                if cancel_check is not None:
                    cancel_check()
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                output.write(chunk)
                checksum.update(chunk)
                downloaded += len(chunk)
                if progress is not None:
                    progress(len(chunk))
        if downloaded != expected_size:
            raise RuntimeError(
                f"Size mismatch for {destination.name}: "
                f"{downloaded} != {expected_size}"
            )
        if checksum.hexdigest().lower() != expected_checksum.lower():
            raise RuntimeError(f"SHA-256 mismatch for {destination.name}")
        temporary.replace(destination)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def format_rate(rate):
    if rate <= 0:
        return ""
    if rate < 1024:
        return f"{rate:.0f} B/s"
    for unit in ("KB/s", "MB/s", "GB/s"):
        rate /= 1024
        if rate < 1024 or unit == "GB/s":
            return f"{rate:.1f} {unit}"
