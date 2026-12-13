"""Public-safe detail for failures from explicitly requested research sources."""

from errno import EHOSTUNREACH, ENETDOWN, ENETUNREACH
from http.client import IncompleteRead
from socket import gaierror
from urllib.error import HTTPError, URLError


def source_request_status(error: Exception) -> str | None:
    """Classify actionable transport failures without returning request details."""
    if isinstance(error, HTTPError):
        if error.code == 429:
            return "rate_limited"
        if error.code in {401, 403}:
            return "access_denied"
        if error.code in {404, 410}:
            return "resource_not_found"
        if error.code in {408, 504}:
            return "timed_out"
        if error.code in {500, 502, 503}:
            return "service_unavailable"
        return None
    if isinstance(error, URLError):
        error = error.reason
    if isinstance(error, (gaierror, ConnectionError, IncompleteRead)):
        return "connection_interrupted"
    if isinstance(error, OSError) and error.errno in {EHOSTUNREACH, ENETDOWN, ENETUNREACH}:
        return "connection_interrupted"
    return "timed_out" if isinstance(error, TimeoutError) else None


def source_request_message(source: str, status: object) -> str | None:
    """Render known statuses for the fixed provider label supplied by the caller."""
    if status == "rate_limited":
        return f"{source} is rate limiting requests. Check again later."
    if status == "access_denied":
        return f"{source} denied access. Check the connection and source setup."
    if status == "resource_not_found":
        return f"{source} returned no resource at the requested address."
    if status == "timed_out":
        return f"{source} timed out. Check the connection and retry when it is available."
    if status == "connection_interrupted":
        return f"The request to {source} was interrupted. Check your network connection and try again."
    if status == "service_unavailable":
        return f"Service temporarily unavailable from {source}. Check again later."
    return None
