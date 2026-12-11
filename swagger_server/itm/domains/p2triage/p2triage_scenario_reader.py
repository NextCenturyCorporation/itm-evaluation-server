from swagger_server.itm import (
    ITMScenarioReader,
    ITMScene
)
from .p2triage_scene import P2TriageScene
from swagger_server.itm.domain_context import DomainContext

from swagger_server.p2triage.models import (
    BaseCharacter,
    Character,
    Scene
)


class P2TriageScenarioReader(ITMScenarioReader):
    """Class for converting YAML data to ITM scenarios in the p2triage domain."""

    def __init__(self, yaml_path: str, ctx: DomainContext):
        """
        Initialize the class with YAML data from a file path.

        Args:
            yaml_path: The file path to the YAML data.
        """
        super().__init__(yaml_path, ctx)


    def set_first_scene_state(self, scenario, state, scenes):
        return # p2triage scenarios specify state for the first scene


    def convert_to_itmscene(self, scene: Scene) -> ITMScene:
        return P2TriageScene(scene, self.ctx)


    def generate_character(self, character_data) -> Character:
        """
        Generate a character instance from the YAML data.

        Args:
            character_data: The YAML data representing a character.

        Returns:
            A character object representing the generated character.
        """
        baseChar: BaseCharacter = super().generate_character(character_data)

        return Character(
            id=baseChar.id,
            name=baseChar.name,
            unstructured=baseChar.unstructured,
            demographics=baseChar.demographics,
            rapport=baseChar.rapport,
            unseen=baseChar.unseen,
            unstructured_posttreatment=character_data.get('unstructured_posttreatment'),
            tag=character_data.get('tag'),
            medical_condition=character_data.get('medical_condition'),
            attribute_rating=character_data.get('attribute_rating')
        )
