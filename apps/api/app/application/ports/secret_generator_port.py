"""Puerto de generacion de secretos aleatorios, para tests reproducibles."""

from __future__ import annotations

from abc import ABC, abstractmethod


class SecretGeneratorPort(ABC):
    @abstractmethod
    def new_secret(self) -> str:
        """Al menos 256 bits aleatorios, en un texto apto para una cabecera HTTP."""
