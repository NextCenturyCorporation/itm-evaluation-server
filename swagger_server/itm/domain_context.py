from __future__ import annotations

import importlib
import builtins
from dataclasses import dataclass
from types import ModuleType
from swagger_server.config_util import Configuration


@dataclass(frozen=True)
class DomainContext:
    name: str
    SUPPORTED_DOMAINS = Configuration.get_config()[builtins.config_group]['SUPPORTED_DOMAINS']


    @classmethod
    def load(cls, domain: str) -> DomainContext:
        if domain not in cls.SUPPORTED_DOMAINS:
            raise ValueError(f"Unsupported domain: {domain!r}")
        ctx = cls(name=domain)
        _ = ctx.models  # Fail fast if the domain's generated models can't be imported
        return ctx

    @property
    def models(self) -> ModuleType:
        return importlib.import_module(f"swagger_server.{self.name}.models")

    def get(self, model_name: str):
        try:
            return getattr(self.models, model_name)
        except AttributeError:
            raise AttributeError(
                f"Model '{model_name}' is not defined for domain '{self.name}'") from None

    def convert(self, obj, model_name: str):
        return self.get(model_name).from_dict(obj.to_dict())