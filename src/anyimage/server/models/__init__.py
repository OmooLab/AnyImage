"""Model adapters selected by the shared catalog."""

from importlib import import_module


def model_adapter(model):
    return import_module(f".{model.adapter}", __package__)
