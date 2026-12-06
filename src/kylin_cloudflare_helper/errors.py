from typing import Any


class AppError(Exception):
    """An error that maps directly to an HTTP response."""

    def __init__(self, status_code: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class CloudflareError(Exception):
    """A failed Cloudflare API call."""

    def __init__(self, status_code: int, errors: list[dict[str, Any]] | None = None, message: str = ""):
        self.status_code = status_code
        self.errors = errors or []
        text = message or "; ".join(f"[{e.get('code')}] {e.get('message')}" for e in self.errors)
        super().__init__(text or f"Cloudflare API error (HTTP {status_code})")

    @property
    def codes(self) -> set[int]:
        return {e.get("code") for e in self.errors if isinstance(e.get("code"), int)}
