class ProviderError(Exception):
    """A provider failed without exposing vendor response bodies or credentials."""


class InvalidRecording(ValueError):
    pass


class SessionLimitError(Exception):
    pass
