from __future__ import annotations
from typing import Callable, Generic, TypeVar
from .errors import ModuleError

T = TypeVar("T")


class Registry(Generic[T]):
    """Name -> implementation. Swap an implementation with register(name, replace=True)."""

    def __init__(self, kind: str):
        self.kind = kind
        self._items: dict[str, T] = {}

    def register(self, name: str, *, replace: bool = False) -> Callable[[T], T]:
        def deco(obj: T) -> T:
            if name in self._items and not replace:
                raise ModuleError(f"registry.{self.kind}", "duplicate", f"{name!r} already registered")
            self._items[name] = obj
            return obj
        return deco

    def get(self, name: str) -> T:
        if name not in self._items:
            raise ModuleError(f"registry.{self.kind}", "unknown", f"no {self.kind} named {name!r}",
                              {"known": sorted(self._items)})
        return self._items[name]

    def names(self) -> list[str]:
        return sorted(self._items)

    def __contains__(self, name: str) -> bool:
        return name in self._items
