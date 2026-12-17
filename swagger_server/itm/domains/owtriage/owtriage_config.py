from swagger_server.itm import (
    ITMActionHandler,
    ITMScenario,
    ITMScenarioReader,
    ITMSession
)

from .owtriage_action_handler import OWTriageActionHandler
from .owtriage_scenario import OWTriageScenario
from .owtriage_scenario_reader import OWTriageScenarioReader
from swagger_server.itm.domain_context import DomainContext

class OwtriageConfig():
    # Implements the ITMDomainConfig protocol

    def get_domain_name(self) -> str:
        return 'owtriage'

    def get_action_handler(self, session: ITMSession, ctx: DomainContext) -> ITMActionHandler:
        return OWTriageActionHandler(session, ctx)

    def get_action_time_filespec(self) -> str:
        return 'swagger_server/itm/data/domains/owtriage/owtriageActionTimes.json'

    def get_scenario(self, yaml_path, session: ITMSession, ctx: DomainContext, ta1_name, training = False) -> ITMScenario:
        return OWTriageScenario(yaml_path, session, ctx, ta1_name, training)

    def get_scenario_reader(self, yaml_path: str, ctx: DomainContext) -> ITMScenarioReader:
        return OWTriageScenarioReader(yaml_path, ctx)
