"""Export requested depth and normal artifacts from one MoGe prediction."""

from pathlib import Path

from ..media import load_ai_input, write_float_exr
from ..model_catalog import get_downloadable_model
from ..models import model_adapter


def _pixel_intrinsics(intrinsics, image_size):
    import numpy as np

    width, height = image_size
    result = np.asarray(intrinsics, dtype=np.float32).copy()
    result[0] *= width
    result[1] *= height
    result[2] = (0.0, 0.0, 1.0)
    return result


def generate_moge_artifacts(
    context,
    parameters,
    *,
    generate_depth,
    normal_space="TANGENT",
):
    """Run MoGe once and write only the requested file artifacts."""
    import numpy as np
    from PIL import Image

    rgba = load_ai_input(parameters["input"])
    rgb = rgba[..., :3]
    context.check_cancelled()
    model = get_downloadable_model(parameters["model"])
    adapter = model_adapter(model)
    session = context.resource("model_manager").get_session(model, parameters["device"])
    level = int(parameters["resolution_level"])
    if generate_depth:
        options = {"refine_steps": parameters["refine_steps"]} if "refine_steps" in parameters else {}
        frame = adapter.infer(session, rgb, level, **options)
        normal = frame["normal"]
    else:
        normal = adapter.infer_normal(session, rgb, level)

    height, width = normal.shape[:2]
    alpha = np.asarray(Image.fromarray(rgba[..., 3]).resize((width, height), Image.Resampling.NEAREST))
    result = {}
    if generate_depth:
        context.progress(0.45, "Generating depth texture")
        intrinsics = _pixel_intrinsics(frame["intrinsics"], (width, height))
        if not np.isfinite(intrinsics).all() or intrinsics[0, 0] <= 0 or intrinsics[1, 1] <= 0:
            raise ValueError("Invalid camera intrinsics")
        result["intrinsics"] = intrinsics.tolist()
        result["depth"] = write_depth_texture(frame, context.directory / "depth.exr", alpha=alpha).name
    context.progress(0.72, "Generating surface normal")
    normal_name = f"{normal_space.lower()}_normal"
    result[normal_name] = write_normal_texture(
        normal, alpha >= 0.1, tuple(parameters["output_size"]),
        context.directory / f"{normal_name.replace('_', '-')}.png",
        normal_space=normal_space,
    ).name
    return result


def write_depth_texture(frame, output_path, *, alpha):
    """Write camera-space XYZ and alpha-weighted model validity as float RGBA."""
    import numpy as np

    points, validity, depth = frame["points"], frame["mask"], frame["depth"]
    alpha = np.asarray(alpha, dtype=np.float32)
    if alpha.shape != validity.shape:
        raise ValueError("Depth Alpha must match the validity dimensions")
    if not np.isfinite(points).all():
        raise ValueError("Point field contains non-finite values")
    if not np.any((validity > 0.5) & np.isfinite(depth) & (depth > 0)):
        raise ValueError("Geometry frame contains no valid depth pixels")
    rgba = np.empty((*validity.shape, 4), dtype=np.float32)
    rgba[..., :3] = points
    rgba[..., 3] = alpha * validity
    return write_float_exr(rgba, output_path)


def write_normal_texture(normal, visibility, output_size, output_path, *, normal_space="TANGENT"):
    """Encode camera normals in flat tangent or image-object space."""
    import numpy as np
    from PIL import Image

    normal = np.asarray(normal, dtype=np.float32)
    if not np.isfinite(normal).all():
        raise ValueError("Normal field contains non-finite values")
    if normal_space == "OBJECT":
        converted = normal[..., (0, 2, 1)] * np.asarray((1.0, 1.0, -1.0), dtype=np.float32)
        empty_normal = (128, 0, 128)
    elif normal_space == "TANGENT":
        converted = normal * np.asarray((1.0, -1.0, -1.0), dtype=np.float32)
        empty_normal = (128, 128, 255)
    else:
        raise ValueError(f"Unsupported normal space: {normal_space}")
    encoded = np.clip((converted + 1.0) * 127.5, 0.0, 255.0).astype(np.uint8)
    encoded[~visibility] = empty_normal
    image = Image.fromarray(encoded, mode="RGB")
    if image.size != output_size:
        image = image.resize(output_size, Image.Resampling.BILINEAR)
    output_path = Path(output_path)
    image.save(output_path)
    return output_path


def generate_depth_plane(context, parameters):
    normal_space = parameters["normal_space"]
    if normal_space not in {"OBJECT", "TANGENT"}:
        raise ValueError(f"Unsupported normal space: {normal_space}")
    context.progress(0.05, "Preparing depth conversion")
    result = generate_moge_artifacts(context, parameters, generate_depth=True, normal_space=normal_space)
    context.check_cancelled()
    context.progress(1.0, "Depth conversion data is ready")
    return result


def generate_cutout(context, parameters):
    context.progress(0.05, "Preparing Cutout Selection")
    result = generate_moge_artifacts(
        context, parameters,
        generate_depth=parameters["generate_depth"], normal_space="OBJECT",
    )
    context.check_cancelled()
    context.progress(1.0, "Cutout artifacts are ready")
    return result
