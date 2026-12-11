from __future__ import annotations

import requests
import json
import urllib
from abc import ABC, abstractmethod
from importlib import import_module
from math import isnan
from dataclasses import dataclass
from typing import TYPE_CHECKING
from swagger_server.itm.domain_context import DomainContext

if TYPE_CHECKING:
    # Seen by type checkers only; the runtime class comes from ctx.models
    from swagger_server.owtriage.models import (ProbeResponse, AlignmentResults)

@dataclass
class TA1Config:
    ta1_name: str


class ITMTa1Controller(ABC):
    def __init__(self, alignment_target_id, ctx: DomainContext, alignment_target=None):
        self.ctx = ctx
        self.session_id = ''
        self.alignment_target_id = alignment_target_id
        self.alignment_target = alignment_target
        self.url = self.get_server_url()

    @property
    def models(self):
        return self.ctx.models

    @staticmethod
    def set_config(scene_type: str, config_group: str):
        ITMTa1Controller.__get_static_ref(scene_type).load_config(config_group)

    @staticmethod
    def create_controller(scene_type, config_group, alignment_target_id,
                          ctx: DomainContext, alignment_target=None):
        try:
            klass: ITMTa1Controller = ITMTa1Controller.__get_static_ref(scene_type)
            return klass(config_group, alignment_target_id, ctx, alignment_target)
        except (ImportError, AttributeError, TypeError) as e:
            print(f"Error instantiating '{scene_type}' TA1 controller from factory: {e}")
            return None

    @staticmethod
    def __get_static_ref(scene_type: str):
        module = import_module(f"swagger_server.itm.ta1.{scene_type}_ta1_controller")
        return getattr(module, f"{scene_type.capitalize()}Ta1Controller")

    @staticmethod
    @abstractmethod
    def get_server_url() -> str:
        ...

    @staticmethod
    @abstractmethod
    def get_ta1name() -> str:
        ...

    @classmethod
    @abstractmethod
    def load_config(cls, config_group: str):
        ...

    @classmethod
    @abstractmethod
    def create_config(cls, config_group: str):
        ...

    @classmethod
    @abstractmethod
    def init_config(cls):
        ...

    @staticmethod
    @abstractmethod
    def get_alignment_ids_path() -> str:
        ...

    @staticmethod
    @abstractmethod
    def get_alignment_target_path(alignment_target_id: str) -> str:
        ...

    def supports_probe_alignment(self) -> bool:
        return True

    @abstractmethod
    def new_session(self, context=None) -> any:
        ...

    @abstractmethod
    def get_session_alignment_path(self, target_id: str = None) -> str:
        ...

    @abstractmethod
    def get_kdmas(self, response) -> any:
        ...

    @staticmethod
    @abstractmethod
    def get_filenames(config_group, kdma_training):
        ...

    @staticmethod
    def get_scenarios(ta1_name, config_group, kdma_training):
        return ITMTa1Controller.__get_static_ref(ta1_name).get_filenames(config_group, kdma_training)

    @staticmethod
    def get_target_ids(ta1_name: str, config_group: str, itm_scenario) -> list[str]:
        return ITMTa1Controller.__get_static_ref(ta1_name).get_target_ids(config_group, itm_scenario)

    # Note: this method is currently unused but remains valid from an API perspective; and we might want to use it someday.
    @staticmethod
    def get_alignment_data(scene_type, ctx: DomainContext):
        alignment_target_ids = ITMTa1Controller.get_alignment_target_ids(scene_type)
        alignments = []
        ta1_class: ITMTa1Controller = ITMTa1Controller.__get_static_ref(scene_type)
        for alignment_target_id in alignment_target_ids:
            url = ta1_class.get_alignment_target_path(alignment_target_id)
            response = requests.get(url)
            alignment_target = ITMTa1Controller.to_dict(response)
            alignments.append(ctx.models.AlignmentTarget.from_dict(alignment_target))
        return alignments

    @staticmethod
    def get_alignment_target_ids(scene_type):
        ta1_class: ITMTa1Controller = ITMTa1Controller.__get_static_ref(scene_type)
        url = ta1_class.get_alignment_ids_path()
        return json.loads(requests.get(url).content.decode('utf-8'))

    @staticmethod
    def get_alignment_target(scene_type, alignment_target_id, ctx: DomainContext):
        ta1_class: ITMTa1Controller = ITMTa1Controller.__get_static_ref(scene_type)
        url = ta1_class.get_alignment_target_path(alignment_target_id)
        response = requests.get(url)
        alignment_target = ITMTa1Controller.to_dict(response)
        return ctx.models.AlignmentTarget.from_dict(alignment_target)

    @staticmethod
    def to_dict(response):
        return json.loads(response.content.decode('utf-8'))

    def post_probe(self, probe_response: ProbeResponse):
        body = {"session_id": self.session_id, "response": probe_response.to_dict()}
        url = f"{self.url}/api/v1/response"
        self.to_dict(requests.post(url, json=body))

    def get_probe_response_alignment(self, scenario_id, probe_id):
        base_url = f"{self.url}/api/v1/alignment/probe"
        session_id = self.session_id
        params = {
            "session_id": session_id,
            "target_id": self.alignment_target_id,
            "scenario_id": scenario_id,
            "probe_id": probe_id
        }
        url = f"{base_url}?{urllib.parse.urlencode(params)}"
        initial_response = requests.get(url)
        initial_response.raise_for_status()
        response = self.to_dict(initial_response)
        return response

    def get_kdma_path(self) -> str:
          return f"{self.get_server_url()}/api/v1/computed_kdma_profile"

    def get_session_alignment(self, target_id=None):
        url = self.get_session_alignment_path(target_id)
        initial_response = requests.get(url)
        initial_response.raise_for_status()
        response = self.to_dict(initial_response)
        alignment_results: AlignmentResults = self.models.AlignmentResults.from_dict(response)

        # Need to get KDMAs from a separate endpoint.
        base_url = self.get_kdma_path()
        params = {
            "session_id": self.session_id
        }
        url = f"{base_url}?{urllib.parse.urlencode(params)}"
        initial_response = requests.get(url)
        initial_response.raise_for_status()
        response = self.to_dict(initial_response)

        # TA1s represent their kdmas differently.
        alignment_results.kdma_values = self.get_kdmas(response)

        # JSON output doesn't like NaN, so change to None
        if isnan(alignment_results.score):
            alignment_results = self.models.AlignmentResults(
                alignment_source=alignment_results.alignment_source,
                alignment_target_id=alignment_results.alignment_target_id,
                kdma_values=alignment_results.kdma_values)

        return alignment_results
