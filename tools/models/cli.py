"""Prepare AnyImage ONNX artifacts and upload them to OmooLab R2."""

import argparse
import hashlib
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"
MODEL_CACHE_DIR = PROJECT_ROOT / ".model-cache"
sys.path.insert(0, str(PROJECT_ROOT / "src/anyimage/server"))
try:
    from model_catalog import BEN3, DOWNLOADABLE_MODELS, REALESRGAN_GENERAL_WDN_X4V3
    from model_download import save_verified_file
finally:
    sys.path.pop(0)

R2_REMOTE = "omoolab-r2:ai-models"
WDN_SOURCE = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-wdn-x4v3.pth"
WDN_SIZE = 4885111
WDN_SHA256 = "1641f8c4464b9f097c9fdda5589273713f67cf59f3d909e0bd688f0cee269dca"

BEN3_SOURCE = "https://huggingface.co/PramaLLC/BEN3/resolve/65375e59851e9ce58ca5033bfa44f4ff75aa00d5/ben3.onnx"
ISOLATED_EXPORTERS = {
    "MOGE3_VITL": "moge3_export.py",
    "HAT_GAN_X4_SHARPER": "hat_export.py",
    "BIREFNET_LITE": "birefnet_export.py",
}


def verify_file(path, size, sha256):
    if not path.is_file():
        return False
    if path.stat().st_size != size:
        raise RuntimeError(f"File has an unexpected size: {path}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise RuntimeError(f"File has an unexpected SHA-256: {path}")
    return True


def download_file(url, destination, size, sha256):
    print(f"Download: {url}")
    downloaded = 0

    def report(count):
        nonlocal downloaded
        downloaded += count
        print(f"\r  {downloaded / 1024**2:.1f} / {size / 1024**2:.1f} MiB", end="", flush=True)

    request = Request(url, headers={"User-Agent": "AnyImage model build"})
    with urlopen(request, timeout=60) as response:
        save_verified_file(response, destination, size, sha256, report, chunk_size=1024**2)
    print()


def export_model(model, directory):
    if model.key == REALESRGAN_GENERAL_WDN_X4V3.key:
        from tools.models.realesrgan_export import export_realesrgan_wdn_x4

        source = MODEL_CACHE_DIR / WDN_SOURCE.rsplit("/", 1)[1]
        if not verify_file(source, WDN_SIZE, WDN_SHA256):
            download_file(WDN_SOURCE, source, WDN_SIZE, WDN_SHA256)
        export_realesrgan_wdn_x4(source, directory / model.files[0][0])
        return
    if model.key not in ISOLATED_EXPORTERS:
        raise RuntimeError(f"No upstream source or builder for {model.key}")
    exporter = ISOLATED_EXPORTERS[model.key]
    subprocess.run(
        ["uv", "run", "--script", str(Path(__file__).with_name(exporter)),
         "--destination", str(directory)],
        cwd=PROJECT_ROOT, check=True,
    )


def prepare_model(model):
    folder = MODELS_DIR / model.directory_name
    for filename, size, sha256 in model.files:
        destination = folder / filename
        if verify_file(destination, size, sha256):
            print(f"Skip existing: {destination.relative_to(PROJECT_ROOT)}")
        elif model.key == BEN3.key and filename == "LICENSE.txt":
            text = Path(__file__).with_name("ben3_license.txt").read_text(encoding="utf-8")
            save_verified_file(BytesIO(text.encode("utf-8")), destination, size, sha256)
        elif model.key == BEN3.key:
            download_file(BEN3_SOURCE, destination, size, sha256)
        elif model.huggingface_repository:
            url = f"https://huggingface.co/{model.huggingface_repository}/resolve/main/{filename}"
            download_file(url, destination, size, sha256)
        else:
            break
    else:
        return

    print(f"Build: {model.directory_name}")
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=f".{model.directory_name}-", dir=MODELS_DIR) as temporary:
        directory = Path(temporary)
        export_model(model, directory)
        for filename, size, sha256 in model.files:
            if not verify_file(directory / filename, size, sha256):
                raise RuntimeError(f"{model.key} export differs from the published catalog")
        for filename, _, _ in model.files:
            destination = folder / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            (directory / filename).replace(destination)


def upload_models():
    executable = shutil.which("rclone")
    if executable is None:
        raise RuntimeError("rclone is not available on PATH")
    for model in DOWNLOADABLE_MODELS.values():
        for filename, _, _ in model.files:
            path = MODELS_DIR / model.directory_name / filename
            remote = f"{R2_REMOTE}/{model.directory_name}/{filename}"
            print(f"Upload: {remote}")
            subprocess.run(
                [executable, "copyto", str(path), remote, "--progress"],
                cwd=PROJECT_ROOT, check=True,
            )


def main():
    parser = argparse.ArgumentParser(description="Prepare models locally or sync them to R2.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("prepare", help="Download or export models and verify them locally")
    commands.add_parser("sync", help="Prepare and verify all models, then upload them to R2")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    for model in DOWNLOADABLE_MODELS.values():
        prepare_model(model)
    if args.command == "sync":
        upload_models()


if __name__ == "__main__":
    main()
