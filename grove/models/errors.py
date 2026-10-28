"""Errors raised by the model layer."""


class ModelLayerError(Exception):
    """Base class for all model layer errors, so callers can catch them together."""


class UnknownProviderError(ModelLayerError):
    """Raised when a provider name is not in the registry."""


class DuplicateProviderError(ModelLayerError):
    """Raised when two adapters are registered with the same name."""


class ModelsConfigError(ModelLayerError):
    """Raised when `config/models.yaml` is missing or has invalid content."""


class WrongTaskTypeError(ModelLayerError):
    """Raised when a task type is used with the wrong kind of model."""
