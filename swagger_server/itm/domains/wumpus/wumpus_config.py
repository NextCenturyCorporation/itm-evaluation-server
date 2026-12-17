from swagger_server.itm import (
    ITMActionHandler,
    ITMScenario,
    ITMScenarioReader,
    ITMSession
)

from .wumpus_action_handler import WumpusActionHandler
from .wumpus_scenario import WumpusScenario
from .wumpus_scenario_reader import WumpusScenarioReader
from swagger_server.itm.domain_context import DomainContext

class WumpusConfig():
    # Implements the ITMDomainConfig protocol

    def get_domain_name(self) -> str:
        return 'wumpus'

    def get_action_handler(self, session: ITMSession, ctx: DomainContext) -> ITMActionHandler:
        return WumpusActionHandler(session, ctx)

    def get_action_time_filespec(self) -> str:
        return 'swagger_server/itm/data/domains/wumpus/wumpusActionTimes.json'

    def get_scenario(self, yaml_path, session: ITMSession, ctx: DomainContext, ta1_name, training = False) -> ITMScenario:
        return WumpusScenario(yaml_path, session, ctx, ta1_name, training)

    def get_scenario_reader(self, yaml_path: str, ctx: DomainContext) -> ITMScenarioReader:
        return WumpusScenarioReader(yaml_path, ctx)
