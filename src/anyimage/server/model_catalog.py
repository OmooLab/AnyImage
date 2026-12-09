"""Model metadata shared by Blender, server downloads and model tools."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    directory_name: str
    family: str
    adapter: str
    tier: str
    enum_value: int
    license_name: str
    description: str
    files: tuple[tuple[str, int, str], ...]
    huggingface_repository: str = ""
    device: str = ""
    tile_border: int = 16


BIREFNET_LITE = ModelSpec(
    "BIREFNET_LITE", "BiRefNet Lite", "birefnet-lite",
    family="background", adapter="onnx_birefnet", tier="Fast", enum_value=1,
    license_name="MIT",
    description="Remove backgrounds at 1024 px processing resolution while preserving soft, semi-transparent edges.",
    files=(
        ("model.onnx", 112968598, "6e2a9844c57b080e95a402722ddcae5660e6f254a04d3e003347f06f587b71fe"),
        ("LICENSE.txt", 1066, "92a7089e0915fc32bc40067560b398f1e6a7a5958abd7d04eda393629a5acefb"),
    ),
)

BEN2_MODEL = ModelSpec(
    "BEN2_BASE", "BEN2 Base", "BEN2-ONNX",
    family="background", adapter="onnx_ben2", tier="Base", enum_value=0,
    license_name="Apache 2.0",
    huggingface_repository="onnx-community/BEN2-ONNX",
    description="Remove backgrounds from general images while preserving foreground transparency.",
    files=(
        ("onnx/model_fp16.onnx", 219121675, "dfdc25f421f32a0d1268e0f2ff2153d340e8f1d52d3dd16f5dc33c1ce85cedf1"),
    ),
)

BIREFNET_HR_MATTING = ModelSpec(
    "BIREFNET_HR_MATTING", "BiRefNet HR-matting (CPU)", "birefnet-hr-matting",
    family="background", adapter="onnx_birefnet", tier="Pro", enum_value=2,
    license_name="MIT",
    device="cpu",
    description=(
        "Remove backgrounds at 2048 px processing resolution while preserving soft, semi-transparent edges. "
        "Runs on CPU and requires more time and memory."
    ),
    files=(
        ("model.onnx", 529467341, "b3abc34843a4d96f669ca9fb1a2a16b3417ab8b91c987573fdbda36d20514133"),
        ("LICENSE.txt", 1066, "92a7089e0915fc32bc40067560b398f1e6a7a5958abd7d04eda393629a5acefb"),
    ),
)

REALESRGAN_GENERAL_WDN_X4V3 = ModelSpec(
    "REALESRGAN_GENERAL_WDN_X4V3", "Real-ESRGAN General WDN x4v3", "realesr-general-wdn-x4v3",
    family="upscale", adapter="onnx_upscale", tier="Fast", enum_value=0,
    license_name="BSD 3-Clause",
    description="Enlarge images to twice their width and height with fast, restrained detail enhancement.",
    files=(
        ("realesr-general-wdn-x4v3.onnx", 4867419, "b021a837f7a0d3f287f9a39e367f581f1e6c3a759a08dc0c1c79c22442729774"),
    ),
)

REALESRGAN_X4PLUS = ModelSpec(
    "REALESRGAN_X4PLUS", "Real-ESRGAN x4plus", "realesrgan-x4plus",
    family="upscale", adapter="onnx_upscale", tier="Base", enum_value=2,
    license_name="BSD 3-Clause",
    huggingface_repository="jonathanst29/tinier-upscale-models",
    description="Enlarge images to twice their width and height with stronger detail enhancement.",
    files=(
        ("realesrgan-x4plus.onnx", 67051618, "4ed6a45a8185bde6c8d7c7790a6e80e3c5b9f608946f634021068dd0fd0473c8"),
    ),
)

HAT_GAN_X4_SHARPER = ModelSpec(
    "HAT_GAN_X4_SHARPER", "HAT Sharper", "hat-gan-x4-sharper",
    family="upscale", adapter="onnx_upscale", tier="Pro", enum_value=4,
    license_name="Apache 2.0",
    tile_border=48,
    description=(
        "Enlarge images to twice their width and height with detailed texture enhancement. "
        "Requires more processing time."
    ),
    files=(
        ("model.onnx", 45874438, "032d8b03c704220a08d91465a822aca252c1d6e63db20c3cf23c5fb67f3d2366"),
        ("LICENSE.txt", 11342, "a91d57ebad8955a1757be7891ca2da8e07493e662f0e34e1e1926571e05f37fc"),
    ),
)

MOGE2_VITS_NORMAL = ModelSpec(
    "MOGE2_VITS_NORMAL", "MoGe-2 ViT-S Normal", "moge-2-vits-normal-onnx",
    family="moge", adapter="onnx_moge2", tier="Fast", enum_value=0,
    license_name="MIT",
    huggingface_repository="Ruicheng/moge-2-vits-normal-onnx",
    description="Generate depth and surface normals with the fastest MoGe-2 option.",
    files=(
        ("model.onnx", 140852051, "24eacb5dc7a2c54c7bc98f7de085ffbed79ad006ea5b664c2c2cdc02ff3a52f0"),
    ),
)

MOGE2_VITB_NORMAL = ModelSpec(
    "MOGE2_VITB_NORMAL", "MoGe-2 ViT-B Normal", "moge-2-vitb-normal-onnx",
    family="moge", adapter="onnx_moge2", tier="Base", enum_value=1,
    license_name="MIT",
    huggingface_repository="Ruicheng/moge-2-vitb-normal-onnx",
    description="Generate depth and surface normals with a balance of processing speed and detail.",
    files=(
        ("model.onnx", 419411850, "bbf14e07a30f11e69d36ab861590123f5598ababcbc8946a063eb4a966f35a21"),
    ),
)

MOGE3_VITL = ModelSpec(
    "MOGE3_VITL", "MoGe-3 ViT-L", "moge-3-vitl-onnx",
    family="moge", adapter="onnx_moge3", tier="Pro", enum_value=3,
    license_name="MIT",
    description="Generate depth and surface normals with MoGe-3, refining the prediction in three steps.",
    files=(
        ("backbone.onnx", 1324190318, "f21246c6921373c8c79ecdb8c78818a79bd2506c2fb88f4d4cdec21b92f725e3"),
        ("refiner.onnx", 157729628, "67ad7297aba18f8ef7939e8f700a5b25c41a19ddb68656bc2cd08b54c248fe2a"),
    ),
)


BACKGROUND_MODELS = {model.key: model for model in (BIREFNET_LITE, BEN2_MODEL, BIREFNET_HR_MATTING)}
UPSCALE_MODELS = {
    model.key: model for model in (REALESRGAN_GENERAL_WDN_X4V3, REALESRGAN_X4PLUS, HAT_GAN_X4_SHARPER)
}
MOGE_MODELS = {model.key: model for model in (MOGE2_VITS_NORMAL, MOGE2_VITB_NORMAL, MOGE3_VITL)}
DOWNLOADABLE_MODELS = {**BACKGROUND_MODELS, **UPSCALE_MODELS, **MOGE_MODELS}

DEFAULT_GEOMETRY_MODEL_KEY = MOGE2_VITS_NORMAL.key
DEFAULT_BACKGROUND_MODEL_KEY = BIREFNET_LITE.key
DEFAULT_UPSCALE_MODEL_KEY = REALESRGAN_GENERAL_WDN_X4V3.key
DEFAULT_MODEL_KEYS = (DEFAULT_GEOMETRY_MODEL_KEY, DEFAULT_BACKGROUND_MODEL_KEY, DEFAULT_UPSCALE_MODEL_KEY)


def get_downloadable_model(model_key):
    try:
        return DOWNLOADABLE_MODELS[model_key]
    except KeyError as error:
        raise ValueError(f"Unknown model: {model_key}") from error
