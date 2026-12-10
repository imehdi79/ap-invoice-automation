class ExtractionError(Exception):
    """This file will not extract, however often we try (no text, not an invoice). HTTP 422."""


class TransientError(Exception):
    """Worth retrying later (model overloaded, network). HTTP 503."""
