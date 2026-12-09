"""MoGe-3 ONNX backbone and sparse refinement inference."""

from dataclasses import dataclass
from pathlib import Path

from .moge_geometry import build_sparse_inputs, model_inputs, postprocess
from .onnx_runtime import create_session as create_runtime_session
from .onnx_runtime import run_session


@dataclass
class Moge3Session:
    backbone: object
    refiner: object


def create_session(model_directory, requested_device="auto"):
    directory = Path(model_directory)
    backbone = create_runtime_session(directory / "backbone.onnx", requested_device)
    try:
        refiner = create_runtime_session(directory / "refiner.onnx", requested_device)
    except BaseException:
        del backbone
        raise
    return Moge3Session(backbone, refiner)


def _resize(array, height, width):
    """Resize an HWC array with half-pixel bilinear sampling."""
    import numpy as np
    from scipy.ndimage import map_coordinates

    y = (np.arange(height) + 0.5) * array.shape[0] / height - 0.5
    x = (np.arange(width) + 0.5) * array.shape[1] / width - 0.5
    coordinates = np.meshgrid(y, x, indexing="ij")
    if array.ndim == 2:
        return map_coordinates(
            array, coordinates, order=1, mode="nearest", prefilter=False
        )
    return np.stack(
        [
            map_coordinates(
                array[..., channel],
                coordinates,
                order=1,
                mode="nearest",
                prefilter=False,
            )
            for channel in range(array.shape[-1])
        ],
        axis=-1,
    )


def _image_normals(normal, image_shape):
    import numpy as np

    normal = _resize(normal[0].transpose(1, 2, 0), *image_shape)
    normal /= np.maximum(np.linalg.norm(normal, axis=-1, keepdims=True), 1e-12)
    return normal


def infer_normal(session, image, resolution_level):
    normal, = run_session(session.backbone, ["normal"], model_inputs(image, resolution_level))
    return _image_normals(normal, image.shape[:2])


def infer(
    session,
    image,
    resolution_level,
    *,
    refine_steps=1,
    fov_x=None,
    source_valid=None,
):
    import numpy as np

    coord, encoder, normal, mask, scale = run_session(
        session.backbone,
        ["coord", "encoder", "normal", "mask", "scale"],
        model_inputs(image, resolution_level),
    )
    for step in range(refine_steps):
        if not np.isfinite(coord).all():
            raise ValueError("MoGe-3 produced non-finite coordinates")
        inputs = build_sparse_inputs(coord)
        inputs.update(coord=coord, encoder=encoder)
        (delta,) = run_session(
            session.refiner,
            ["delta"],
            inputs,
            release_memory=step == refine_steps - 1,
        )
        coord[..., 2] += delta
        del inputs, delta
    height, width = image.shape[:2]
    coord = _resize(coord[0], height, width)
    depth = np.exp(coord[..., 2:])
    points = np.concatenate((coord[..., :2] * depth, depth), axis=-1)
    normal = _image_normals(normal, (height, width))
    mask = 1.0 / (1.0 + np.exp(-np.clip(_resize(mask[0, 0], height, width), -80, 80)))
    return postprocess(
        {
            "points": points[None],
            "normal": normal[None],
            "mask": mask[None],
            "metric_scale": np.exp(scale),
        },
        fov_x=fov_x,
        source_valid=source_valid,
    )
