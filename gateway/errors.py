"""Errors raised by the gateway. Callers catch GatewayError (or a subclass)."""


class GatewayError(Exception):
    """Base class for every gateway failure."""


class SchemaValidationError(GatewayError):
    """The model's output did not match the requested schema after all attempts."""


class ProviderError(GatewayError):
    """The provider could not be used: no key, unreachable, or an unsupported model."""
