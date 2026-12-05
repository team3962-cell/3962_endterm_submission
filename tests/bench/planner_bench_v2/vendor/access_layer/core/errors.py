from __future__ import annotations
from typing import Any


class ModuleError(Exception):
    """Structured error. Every module raises this and names itself in `module`."""

    def __init__(self, module: str, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"[{module}] {code}: {message}")
        self.module = module
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"module": self.module, "code": self.code, "message": self.message, "details": self.details}
