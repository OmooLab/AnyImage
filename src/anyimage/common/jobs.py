"""Keep Python API binding errors in the job queue."""

from ..runtime import runtime


def submit_failed(error, on_done):
    """Report a binding failure through the same Job and callback as execution failures."""
    def fail():
        yield from ()
        raise error

    return runtime.submit(fail(), on_done=on_done)
