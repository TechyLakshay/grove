"""Errors raised by the model layer."""


class ModelLayerError(Exception):
    """Base class for all model layer errors, so callers can catch them together."""


class UnknownProviderError(ModelLayerError):
    """Raised when a provider name is not in the registry."""


class DuplicateProviderError(ModelLayerError):
    """Raised when two adapters are registered with the same name."""


class ModelsConfigError(ModelLayerError):
    """Raised when `config/models.yaml` is missing or has invalid content."""


class ModelsSetupError(ModelLayerError):
    """Raised at startup when a configured provider is missing a key, a package, or a feature."""


class WrongTaskTypeError(ModelLayerError):
    """Raised when a task type is used with the wrong kind of model."""
