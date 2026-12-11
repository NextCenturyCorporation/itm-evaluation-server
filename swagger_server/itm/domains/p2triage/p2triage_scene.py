from swagger_server.itm import ITMScene
from swagger_server.itm.domain_context import DomainContext

class P2TriageScene(ITMScene):
    """
    Class for managing a p2triage scene in the ITM system.
    """

    def __init__(self, scene, ctx: DomainContext):
        """
        Initialize an instance of P2TriageScene.
        """
        super().__init__(scene, ctx)

    def get_valid_action_types(self, state):
        return [] # Don't add actions in this domain
