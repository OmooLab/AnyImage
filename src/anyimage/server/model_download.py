import hashlib
import http.client
import os
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener, urlopen

HF_ENDPOINT = "https://huggingface.co"
R2_ENDPOINT = "https://models.omoolab.xyz"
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


_download_opener = build_opener(ProxyHandler(), _ShortConnectHTTPSHandler())


class DownloadProgressReporter:
    def __init__(self, progress_callback, label, clock=time.monotonic, *, mirror=False):
        self.progress_callback = progress_callback
        self.label = label
        self.mirror = mirror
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
        message = "Downloading {item} (mirror)" if self.mirror else "Downloading {item}"
        args = {"item": self.label}
        if elapsed > 0:
            message += " {rate}"
            args["rate"] = format_rate(current / elapsed)
        self.progress_callback(progress, message, **args)


def download_model(model, model_dir, progress, cancel_check):
    """Download the catalog files from Hugging Face, then the R2 mirror."""
    model_dir = Path(model_dir)
    sources = []
    if model.huggingface_repository:
        sources.append((HF_ENDPOINT, hf_file_url, model.huggingface_repository))
    sources.append((R2_ENDPOINT, r2_file_url, model.directory_name))

    total_size = sum(size for _, size, _ in model.files)
    failures = []
    for source, file_url, directory in sources:
        cancel_check()
        mirror = source == R2_ENDPOINT
        message = "Downloading {item} (mirror)" if mirror else "Downloading {item}"
        progress(0.05, message, item=model.label)
        reporter = DownloadProgressReporter(progress, model.label, mirror=mirror)
        downloaded = 0

        def on_chunk(count):
            nonlocal downloaded
            downloaded += count
            reporter.report(downloaded, total_size)

        try:
            for path, size, checksum in model.files:
                destination = model_dir / path
                request = Request(file_url(directory, path), headers={"User-Agent": "AnyImage"})
                opener = _download_opener.open if request.type == "https" else urlopen
                with opener(request) as response:
                    save_verified_file(response, destination, size, checksum, on_chunk, cancel_check)
        except Exception as error:
            cancel_check()
            failures.append((source, error))
            continue
        progress(0.95, "{model} ready", model=model.label)
        return
    detail = "; ".join(f"{source}: {error}" for source, error in failures)
    raise RuntimeError(f"All download sources failed: {detail}")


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


def r2_file_url(directory, filename):
    return f"{R2_ENDPOINT}/{quote(directory)}/{quote(filename)}"


def hf_file_url(repository, filename):
    """Hugging Face resolve URL for a direct, metadata-free download."""
    endpoint = (os.environ.get("HF_ENDPOINT") or HF_ENDPOINT).rstrip("/")
    return f"{endpoint}/{repository}/resolve/main/{quote(filename)}"


def format_rate(rate):
    if rate <= 0:
        return ""
    if rate < 1024:
        return f"{rate:.0f} B/s"
    for unit in ("KB/s", "MB/s", "GB/s"):
        rate /= 1024
        if rate < 1024 or unit == "GB/s":
            return f"{rate:.1f} {unit}"
