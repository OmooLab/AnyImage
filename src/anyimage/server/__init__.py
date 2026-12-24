"""Any Image Job Server without Blender dependencies."""

from blendjob import JobServer

server = JobServer("Any Image Job Server")


def _run_model_job(handler, context, parameters):
    from .models.onnx_runtime import OnnxResourceError

    try:
        return handler(context, parameters)
    except (OnnxResourceError, MemoryError) as error:
        context.resource("model_manager").clear()
        if isinstance(error, MemoryError):
            raise RuntimeError(
                "Model processing exceeded available system memory. "
                "Reduce Maximum AI Input Size or model resolution, then try again."
            ) from error
        raise


@server.resource("model_manager")
def create_model_manager(job_server):
    from .model_manager import ModelManager

    return ModelManager(job_server.root / "models")


@server.function
def download_model(context, parameters):
    from .model_catalog import get_downloadable_model

    model = get_downloadable_model(parameters["model"])
    manager = context.resource("model_manager")
    return manager.download(context, model, use_mirror=parameters["use_mirror"])


@server.function
def remove_bg(context, parameters):
    from .functions import remove_bg

    return _run_model_job(remove_bg, context, parameters)


@server.function
def upscale_image(context, parameters):
    from .functions import upscale

    return _run_model_job(upscale, context, parameters)


@server.function
def generate_depth_plane_geometry(context, parameters):
    from .geometry.prediction_artifacts import generate_depth_plane

    return _run_model_job(generate_depth_plane, context, parameters)


@server.function
def generate_cutout_artifacts(context, parameters):
    from .geometry.prediction_artifacts import generate_cutout

    return _run_model_job(generate_cutout, context, parameters)


@server.function
def generate_panorama_geometry(context, parameters):
    from .geometry.panorama import generate_panorama

    return _run_model_job(generate_panorama, context, parameters)
