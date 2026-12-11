from swagger_server.owtriage.models import (
    Scene, State
)
from swagger_server.itm import ITMScene
from swagger_server.itm.domain_context import DomainContext

class OWTriageScene(ITMScene):
    """
    Class for managing a owtriage scene in the ITM system.
    """

    def __init__(self, scene: Scene, ctx: DomainContext):
        """
        Initialize an instance of OWTriageScene.
        """
        super().__init__(scene, ctx)

    def get_valid_action_types(self, state: State):
        return [] # Don't add actions in this domain
