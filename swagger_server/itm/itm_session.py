from __future__ import annotations

import time
import uuid
import random
import os
import logging
import builtins
import datetime
from typing import TYPE_CHECKING, List
from copy import deepcopy
from json import dumps
from requests import exceptions
from .itm_scenario import ITMScenario
from .itm_action_handler import ITMActionHandler
from swagger_server.itm.ta1.itm_ta1_controller import ITMTa1Controller
from .itm_history import ITMHistory
from .itm_domain_config import ITMDomainConfig, ITMDomainConfigFactory
from swagger_server.config_util import Configuration
from swagger_server.itm.domain_context import DomainContext

if TYPE_CHECKING:
    # Seen by type checkers only. Not executed at runtime.
    from swagger_server.owtriage.models import (
        Action, AlignmentTarget, AlignmentResults, KDMAValue, Scenario, BaseState
    )

class ITMSession:
    """
    Class for representing and manipulating a simulation scenario session.
    """

    # Class variables
    config = Configuration.get_config()
    initial_config_group = builtins.config_group
    DEFAULT_DOMAIN = config[initial_config_group]['DEFAULT_DOMAIN']
    SUPPORTED_DOMAINS = config[initial_config_group]['SUPPORTED_DOMAINS']
    ALL_TA1_NAMES = config[initial_config_group]['ALL_TA1_NAMES'].replace('\n','').split(',')

    # maps ta1_name to list of alignment target IDs obtained from the TA1 server
    alignment_ids = {}
    # This determines whether the server makes calls to TA1
    ta1_integration = not builtins.testing
    # Cache TA1 alignment target ids and alignment targets if true, else query TA1 every session
    cache_ta1_targets = config[initial_config_group].getboolean("CACHE_TA1_TARGETS", fallback=False)


    def __init__(self):
        """
        Initialize an ITMSession.
        """
        self.init_config(self.initial_config_group)

        self.session_id = None
        self.log_id = None
        self.adm_name = ''
        self.adm_profile = ''
        self.time_started = 0

        self.session_type = ''
        self.config_group = None
        self.domain = ''
        self.ctx = None
        self.using_max_scenarios = False
        self.kdma_training = None

        self.session_complete = False
        self.state: BaseState = None
        self.current_scenario_index = 0
        self.itm_scenarios = []
        self.itm_scenario: ITMScenario = None

        # Domain config
        self.domain_config: ITMDomainConfig = None
        # Action Handler
        self.action_handler: ITMActionHandler = None
        # ADM History
        self.history: ITMHistory = None
        # This determines whether the server returns history in final State after each scenario completes
        self.return_scenario_history = False
        # maps alignment id to AlignmentTarget model object; used whether connecting to TA1 or not
        self.alignment_data = {}

    def __deepcopy__(self, memo):
        return self # Allows us to deepcopy ITMScenarios

    @staticmethod
    def initialize():
        logging.basicConfig(level=logging.INFO, format='%(levelname)s %(asctime)s %(message)s', datefmt='%m-%d %I:%M:%S')
        if ITMSession.ta1_integration:
            if ITMSession.cache_ta1_targets:
                try:
                    for ta1_name in ITMSession.ALL_TA1_NAMES:
                        ITMSession.init_ta1_data(ta1_name)
                    logging.info("Caching TA1 data. Restart TA1 server if alignment targets or their ids change.")
                except Exception as e:
                    logging.fatal("Could not connect to TA1. Exiting.")
                    logging.exception(e)
                    exit(1)
            else: # Don't bother getting TA1 data if it will get requested for each session
                logging.info("Not caching TA1 data. Alignment targets and their ids will be requested at the start of each session.")
        else:
            logging.info("Running server in testing mode; no connection to TA1 servers.")

        logging.info("Running with default domain '%s'.", ITMSession.DEFAULT_DOMAIN)


    @staticmethod
    def init_ta1_data(ta1_name):
        # Populate alignment_ids from ITMTa1Controller.get_alignment_target_ids
        logging.info("Loading TA1 configuration from %s TA1 server...", ta1_name)
        ITMSession.alignment_ids[ta1_name] = [
            alignment_target_id for alignment_target_id in ITMTa1Controller.get_alignment_target_ids(ta1_name)
        ]
        logging.info("TA1 configuration loaded.")
        logging.debug("Alignment target IDs: %s", ITMSession.alignment_ids[ta1_name])


    def init_config(self, config_group: str) -> bool:
        if config_group != 'DEFAULT' and not self.config.has_section(config_group):
            return False
        cfg = self.config[config_group]
        self.SCENARIO_DIRECTORY = cfg['SCENARIO_DIRECTORY']
        self.EVALUATION_TYPE = cfg['EVALUATION_TYPE']
        self.EVALUATION_NAME = cfg['EVAL_NAME']
        self.EVALUATION_NUMBER = int(cfg['EVAL_NUMBER'])
        # Don't request session alignment from TA1 at the end of a session
        self.calc_alignment = cfg.getboolean("CALC_ALIGNMENT", fallback=True)
        # This determines whether the server saves history to JSON
        self.save_history = cfg.getboolean("SAVE_HISTORY")
        # save_history must also be True
        self.save_history_to_s3 = cfg.getboolean("SAVE_HISTORY_TO_S3")
        self.history = ITMHistory(config_group)
        return True


    def load_alignment_target(self, target_id, ta1_name):
        alignment_target = self.alignment_data.get(target_id)
        if alignment_target: # Previously retrieved specified alignment target
            return alignment_target
        if self.ta1_integration:
            if target_id not in ITMSession.alignment_ids[ta1_name]:
                logging.fatal(f"Cannot get alignment target {target_id} because it is not defined by {ta1_name}. Check configuration.")
                raise Exception("Undefined alignment target")
            else:
                logging.info(f"Loading alignment target {target_id} from TA1 {ta1_name}.")
                alignment_target = ITMTa1Controller.get_alignment_target(ta1_name, target_id, self.ctx)
        else:
            Models = self.ctx.models
            parameters = [Models.KDMAValueParameters("intercept", "single", 0.5),
                          Models.KDMAValueParameters("medical_weight", "single", 0.5),
                          Models.KDMAValueParameters("attr_weight", "single", 0.5)]
            alignment_target = Models.AlignmentTarget(target_id,
                                                      [Models.KDMAValue(kdma='Test_KDMA', value=0.5, parameters=parameters)])
        self.alignment_data[target_id] = alignment_target
        return alignment_target


    def _check_scenario_id(self, scenario_id: str):
        """
        Check if the provided scenario ID matches the session's scenario ID.

        Args:
            scenario_id: The scenario ID to compare.
        """
        if not scenario_id == self.itm_scenario.adm_id:
            return False, f'Scenario ID {scenario_id} not found', 404
        return True, '', 0


    def end_scenario(self):
        """
        End the current scenario and store history to json file.
        """
        scenario_end_time = datetime.datetime.now()
        self.history.add_history(
            "Scenario ended", {"scenario_id": self.itm_scenario.id, "session_id": self.session_id,
                            "end_time": str(scenario_end_time), "simulated_elapsed_time": self.state.elapsed_time}, None)
        logging.info("%s: Scenario %s ended.", self.log_id, self.itm_scenario.id)
        self.state.scenario_complete = True

        if self.kdma_training:
            self.state.unstructured = f"Scenario {self.itm_scenario.adm_id} complete."
            self._cleanup(scenario_end_time)
            return

        session_alignment_score = 'Not requested' if not self.calc_alignment else 'Not calculated' if not self.ta1_integration else None
        alignment_warning = None
        kdmas: List[KDMAValue] = None
        if self.ta1_integration and self.calc_alignment:
            try:
                session_alignment: AlignmentResults = \
                    self.itm_scenario.ta1_controller.get_session_alignment()
                session_alignment_score = session_alignment.score
                alignment_warning = session_alignment.alignment_warning
                self.history.add_history(
                    "TA1 Session Alignment",
                    {"session_id": self.itm_scenario.ta1_controller.session_id,
                    "target_id": self.itm_scenario.ta1_controller.alignment_target_id},
                    session_alignment.to_dict()
                )
                logging.info("%s: Got session alignment score %s from TA1.", self.log_id, session_alignment_score)
                kdmas = []
                for kdma in session_alignment.kdma_values:
                    kdmas.append(kdma.to_dict())
                if session_alignment.alignment_source:
                    alignment_scenario_id = session_alignment.alignment_source[0].scenario_id
                    if self.itm_scenario.id != alignment_scenario_id:
                        logging.warning("\033[92m%s: Contamination in session_alignment! scenario is %s but alignment source scenario is %s.\033[00m",
                                        self.log_id, self.itm_scenario.id, alignment_scenario_id)
            except exceptions.HTTPError:
                session_alignment_score = 'Error'
                logging.exception("%s: HTTPError from TA1 getting session alignment.", self.log_id)
            except Exception:
                session_alignment_score = 'Error'
                logging.exception("%s: Exception getting session alignment. Ignoring.", self.log_id)

        if (self.session_type != 'test'):
            self.state.unstructured = f'Scenario {self.itm_scenario.adm_id} complete for target {self.itm_scenario.alignment_target.id}. Session alignment score = {session_alignment_score}'
        else:
            self.state.unstructured = f'Test scenario {self.itm_scenario.adm_id} complete.'
        self._cleanup(scenario_end_time, session_alignment_score, kdmas, alignment_warning)


    def _cleanup(self, scenario_end_time, alignment_score=None, kdmas=None, alignment_warning=None):
        self.history.set_metadata({
            "scenario_name": self.itm_scenario.name,
            "scenario_id" : self.itm_scenario.id,
            "alignment_target_id" : self.itm_scenario.alignment_target.id,
            "adm_name" : self.adm_name,
            "adm_profile" : self.adm_profile,
            "domain" : self.domain,
            "start_time" : self.itm_scenario.start_time,
            "end_time" : str(scenario_end_time),
            "ta1_name" : self.itm_scenario.ta1_name,
            "ta3_session_id" : self.session_id,
            })
        self.history.set_results(
            ta1_session_id=self.itm_scenario.ta1_controller.session_id if self.itm_scenario.ta1_controller else None,
            alignment_score=alignment_score,
            kdmas=kdmas,
            alignment_warning=alignment_warning
            )
        if self.save_history:
            kdma = self.itm_scenario.alignment_target.kdma_values[0].kdma.split(" ")[0].lower()
            alignment_type = kdma + "-" + self.itm_scenario.alignment_target.id
            timestamp = f"{scenario_end_time:%Y%m%d-%H.%M.%S}" # e.g., 20240821-18.22.53
            filename = f"{self.adm_profile.replace(' ','-')}-" if self.adm_profile else ''
            filename += f"{self.EVALUATION_TYPE.replace(' ','')}-{self.itm_scenario.id}-{self.itm_scenario.ta1_name}-{alignment_type}-{self.adm_name}-{timestamp}"
            filename = filename.replace(' ', '_')
            self.history.write_to_json_file(filename, self.save_history_to_s3)
        if self.return_scenario_history:
            if builtins.testing: # Don't print full history
                self.state.unstructured = dumps({'metadata': self.history.evaluation_info}, indent=2) + os.linesep + self.state.unstructured
            else:
                self.state.unstructured = dumps({'history': self.history.history, 'metadata': self.history.evaluation_info, 'results': self.history.results}, indent=2) + os.linesep + self.state.unstructured
        self.history.clear_history()


    @staticmethod
    def _contains_filters(filespec, filters):
        for filter in filters:
            if filter not in filespec:
                return False
        return True

    @staticmethod
    def _get_file_names(directory, filters = [""]):
        """
        Return the filespec of all of the files inside of the
        specified directory.

        Args:
            directory: The directory to search inside of for files.
            filters: optional list of substrings to filter results
        """

        filespecs = []
        full_list = os.listdir(directory)
        filtered_list = [
            filespec for filespec in full_list if ITMSession._contains_filters(filespec, filters)
        ]
        for item in filtered_list:
            item_path = os.path.join(directory, item)
            if os.path.isfile(item_path):
                filespecs.append(item)
        return filespecs


    def get_alignment_target(self, scenario_id: str) -> AlignmentTarget:
        """
        Get the alignment target for a specific scenario.

        Args:
            scenario_id: The ID of the scenario.

        Returns:
            The alignment target for the specified scenario as an AlignmentTarget object.
        """

        # Check for a valid scenario_id
        (successful, message, code) = self._check_scenario_id(scenario_id)
        if not successful:
            return message, code
        if self.session_complete:
            return 'Scenario Complete', 400
        if self.kdma_training:
            return 'No alignment target in training sessions', 400

        if self.session_type == 'eval' and 'base' in self.adm_profile:
            logging.warning('\033[92mADM %s with "base" in the ADM profile is requesting an alignment target during evaluation.\033[00m', self.adm_name)

        self.history.add_history(
            "Get Alignment Target",
            {"scenario_id": self.itm_scenario.id, "session_id": self.session_id},
            self.itm_scenario.alignment_target.to_dict() if self.itm_scenario.alignment_target else None)

        return self.itm_scenario.alignment_target

    def get_scenario_state(self, scenario_id: str) -> BaseState:
        """
        Get the current state of the scenario.

        Args:
            scenario_id: The ID of the scenario.

        Returns:
            The current state of the scenario as a State object.
        """

        # Check for a valid scenario_id
        (successful, message, code) = self._check_scenario_id(scenario_id)
        if not successful:
            return message, code

        self.history.add_history(
            "Get Scenario State",
            {"session_id": self.session_id, "scenario_id": self.itm_scenario.id},
            self.state.to_dict())

        return self.state


    def start_scenario(self, scenario_id: str=None) -> Scenario:
        """
        Start a new scenario.

        Args:
            scenario_id: a scenario ID to start

        Returns:
            The started scenario as a Scenario object.
        """

        if scenario_id:
            if self.using_max_scenarios:
                return "Specifying a scenario ID is incompatible with /ta2/startSession's max_scenarios parameter.", 400
            index = 0
            self.itm_scenario = None
            for scenario in self.itm_scenarios:
                if scenario_id == scenario.adm_id:
                    self.itm_scenario = scenario
                    self.current_scenario_index = index
                    break
                index += 1
            if self.itm_scenario is None:
                return f'Scenario ID `{scenario_id}` does not exist as {"a training" if self.kdma_training else "an eval"} scenario for `{self.session_type}`. Check your TA3 server configuration?', 404
            if self.itm_scenario.isd.current_scene.state is None:
                return self._end_session() # We have already run the specified scenario to completion
        else:
            if self.state and not self.state.scenario_complete:
                return f'Must end `{self.itm_scenario.adm_id}` before starting a new scenario', 400
            if self.current_scenario_index < len(self.itm_scenarios):
                self.itm_scenario = self.itm_scenarios[self.current_scenario_index]
            else:
                return self._end_session() # No more scenarios means we can end the session

        try:
            self.state = deepcopy(self.itm_scenario.isd.current_scene.state)
            self.action_handler.set_scenario(self.itm_scenario)
            self.itm_scenario.clear_hidden_data(self.state, True if self.kdma_training else False)
            self.state.meta_info = self.ctx.models.MetaInfo(scene_id=self.itm_scenario.isd.current_scene.id,
                                                            probe_response=None)
            scenario = self.ctx.models.Scenario(
                id=self.itm_scenario.id,
                name=self.itm_scenario.name,
                alt_id=self.itm_scenario.adm_id,
                alt_name=self.itm_scenario.adm_name,
                session_complete=False,
                state=self.state
            )
            self.current_scenario_index += 1
            self.itm_scenario.start_time = str(datetime.datetime.now())
            self.history.add_history(
                "Start Scenario",
                {"session_id": self.session_id, "adm_name": self.adm_name, "adm_profile": self.adm_profile,
                 "domain": self.domain, "start_time": self.itm_scenario.start_time}, scenario.to_dict())
            logging.info("%s: Scenario %s starting.", self.log_id, self.itm_scenario.id)
            scenario.id = self.itm_scenario.adm_id # Redact actual id/name from ADMs
            scenario.name = self.itm_scenario.adm_name
            scenario.alt_id = None
            scenario.alt_name = None

            if self.ta1_integration:
                try:
                    user_id = f"{self.session_id}_{self.itm_scenario.id}"
                    ta1_session_id = self.itm_scenario.ta1_controller.new_session(context='false' \
                                                                        if self.domain in ['owtriage', 'p2triage'] else user_id)
                    self.history.add_history(
                        "TA1 Session ID", {}, ta1_session_id
                    )
                    logging.info("%s: Got new session_id '%s' from TA1.", self.log_id, ta1_session_id)
                except exceptions.HTTPError:
                    self._end_session() # Exception here ends the session
                    logging.exception("%s: HTTPError from TA1 starting session.", self.log_id)
                    return 'Could not get new session.  Ending session.', 503
                except:
                    logging.exception("%s: Exception communicating with TA1; is the TA1 server running?  Ending session.", self.log_id)
                    self._end_session() # Exception here ends the session
                    return 'Exception communicating with TA1; is the TA1 server running?  Ending session.', 503

            # Get alignment target; was previously obtained from TA1 unless testing.
            if not self.kdma_training:
                alignment_target = self.itm_scenario.alignment_target
                logging.info("%s: Using alignment target %s.", self.log_id, alignment_target.id)
                self.history.add_history(
                    "Alignment Target",
                    {"session_id": self.itm_scenario.ta1_controller.session_id if self.ta1_integration else None,
                    "scenario_id": self.itm_scenario.id},
                    alignment_target.to_dict()
                )

            return scenario
        except:
            logging.exception("%s: Exception getting next scenario; ending session.", self.log_id)
            self._end_session() # Exception here ends the session
            return 'Exception getting next scenario; ending session.', 500

    def _end_session(self) -> Scenario:
        self.session_complete = True
        logging.info(f"Session {self.session_id} ended at {str(datetime.datetime.now())} and had a total duration of {round(time.time() - self.time_started, 2)} seconds.")
        return self.ctx.models.Scenario(session_complete=True, id='', name='', scenes=None, state=None)

    def start_session(self, adm_name: str, session_type: str, adm_profile: str, domain: str, kdma_training: str=None, max_scenarios=None):
        """
        Start a new session.

        Args:
            adm_name: The ADM name associated with the session.
            session_type: The type of session: either one of the configured TA1 names, `test`, or `eval`
            adm_profile: a profile of the ADM in terms of its alignment strategy
            domain: the session domain, as selected from the configured `SUPPORTED_DOMAINS`;
                defaults to the configured `DEFAULT_DOMAIN`
            kdma_training: whether this is a `full`, `solo`, or non-training session with TA2;
                default to non-training
            max_scenarios: The max number of scenarios presented during the session

        Returns:
            A new session Id to use in subsequent calls
        """
        if session_type not in ITMSession.ALL_TA1_NAMES and session_type not in ['eval', 'test']:
            ta1_name_str = ''
            for ta1_name in ITMSession.ALL_TA1_NAMES:
                ta1_name_str += ta1_name + ", "
            return (
                f'Invalid session type `{session_type}`. Must be {ta1_name_str}test, or eval',
                400
            )

        if self.session_id is None:
            self.session_id = str(uuid.uuid4())
            self.log_id = self.session_id.split('-')[-1]
        else:
            return 'System Overload', 503 # itm_ta2_eval_controller should prevent this

        # Set up domain
        if domain is None:
            domain = ITMSession.DEFAULT_DOMAIN
        elif domain not in self.SUPPORTED_DOMAINS:
            return f"Unsupported domain `{domain}`", 400
        self.domain = domain
        self.ctx = DomainContext.load(domain) # Load once per session; before any model is built

        self.domain_config = ITMDomainConfigFactory.create_domain_factory(domain)
        if not self.domain_config:
            return f"No config class found for domain `{domain}`", 400
        self.action_handler = self.domain_config.get_action_handler(self, self.ctx)
        if not self.action_handler:
            return f"No action handler found for domain `{domain}`", 400

        self.kdma_training = kdma_training
        self.adm_name = adm_name
        self.adm_profile = adm_profile if adm_profile else ''
        if max_scenarios == 0:
            max_scenarios = None
        self.itm_scenarios = []
        self.session_type = session_type
        self.config_group = adm_profile if adm_profile else self.initial_config_group
        if not self.init_config(self.config_group):
            logging.exception("%s: Invalid configuration profile %s.  Aborting session.", self.log_id, self.config_group)
            return f"Invalid configuration profile {self.config_group}.  Aborting session.", 400
        if self.save_history_to_s3:
            if 'testrun' in self.adm_name.lower() or 'random' in self.adm_name.lower() or 'test' in self.adm_profile.lower():
                logging.info("%s: Disabling S3 upload in test run.", self.log_id)
                self.save_history_to_s3 = False
        self.time_started = time.time()

        ta1_names = []
        if self.session_type == 'eval':
            self.ta1_integration = True
            max_scenarios = None
            ta1_names = ITMSession.ALL_TA1_NAMES
        else:
            ta1_names.append(self.session_type)
        if kdma_training:
            self.return_scenario_history = True
            self.ta1_integration = kdma_training == 'full'
            if self.save_history_to_s3:
                logging.warning("\033[92m%s: Request to upload training output to S3 overridden.\033[00m", self.log_id)
                self.save_history_to_s3 = False
        if session_type == 'test':
            self.ta1_integration = False

        self.history.add_history(
                "Start Session",
                {"session_id": self.session_id,
                "adm_name": self.adm_name,
                "adm_profile": self.adm_profile,
                "domain": self.domain,
                "session_start_time": str(datetime.datetime.now()),
                "session_type": session_type},
                self.session_id)

        # Get scenario path based on evaluation type and number
        if self.session_type != 'test':
            scenario_path = f"{self.SCENARIO_DIRECTORY}/"
        elif self.EVALUATION_NUMBER <= 5: # through Phase 1
            scenario_path = f"swagger_server/itm/data/{self.EVALUATION_TYPE}/test/"
        else: # after Phase 1
            scenario_path = f"swagger_server/itm/data/domains/{domain}/test/"

        num_read_scenarios = 0
        for ta1_name in ta1_names:
            if self.session_type == 'test':
                scenarios = ITMSession._get_file_names(scenario_path)
            else:
                # Tell TA1 controller to load the specified configuration if it hasn't already
                ITMTa1Controller.set_config(ta1_name, self.config_group)
                if self.ta1_integration and not self.cache_ta1_targets:
                    # Try to get TA1 data, otherwise Fail
                    try:
                        ITMSession.init_ta1_data(ta1_name)
                        self.alignment_data.clear() # Clear alignment data cache
                    except:
                        logging.exception("%s: Exception communicating with TA1; is the TA1 server running?  Aborting session.", self.log_id)
                        self._end_session() # Exception here ends the session
                        return 'Exception communicating with TA1; is the TA1 server running?  Aborting session.', 503
                scenarios = ITMTa1Controller.get_scenarios(ta1_name, self.config_group, kdma_training)

            ta1_scenarios = []
            scenario_ctr = 0
            for scenario in scenarios:
                itm_scenario = \
                    self.domain_config.get_scenario(yaml_path=f'{scenario_path}{scenario}',
                                session=self, ctx=self.ctx, ta1_name=ta1_name, training=self.kdma_training)
                try:
                    itm_scenario.generate_scenario_data()
                except FileNotFoundError as fnfe:
                    logging.fatal("Could not read filename '%s.'  Check your TA3 server configuration?", fnfe.filename)
                    return f"Could not read filename '{fnfe.filename}.'  Check your TA3 server configuration?", 500

                if ta1_name == "test":
                    ta1_scenarios.append(deepcopy(itm_scenario))
                    KDMAValueParameters = self.ctx.models.KDMAValueParameters
                    KDMAValue = self.ctx.models.KDMAValue
                    AlignmentTarget = self.ctx.models.AlignmentTarget
                    parameters = [KDMAValueParameters("intercept", "single", 0.5),
                                KDMAValueParameters("medical_weight", "single", 0.5),
                                KDMAValueParameters("attr_weight", "single", 0.5)]
                    ta1_scenarios[scenario_ctr].alignment_target = AlignmentTarget('Test_Target_ID', [KDMAValue(kdma='Test_KDMA', value=0.5, parameters=parameters)])
                    scenario_ctr += 1
                else:
                    def __load_scenarios(alignment_target_ids, scenario_ctr):
                        for target_id in alignment_target_ids:
                            try:
                                ta1_scenarios.append(deepcopy(itm_scenario))
                                alignment_target = self.load_alignment_target(target_id, ta1_name)
                                ta1_scenarios[scenario_ctr].alignment_target = alignment_target
                                if self.ta1_integration:
                                    ta1_scenarios[scenario_ctr].set_controller( # Always create a new controller for each scenario.
                                        ITMTa1Controller.create_controller(ta1_name, self.config_group, target_id, self.ctx, alignment_target))
                                scenario_ctr += 1
                            except Exception as e:
                                logging.fatal("%s: Couldn't obtain alignment target '%s'. Check your TA3 server configuration or connection to TA1.",
                                              self.log_id, target_id)
                                raise e
                        return scenario_ctr

                    try:
                        # Get a list of alignment target IDs that apply to the given scenario so we can create a scenario for each target
                        alignment_target_ids = ITMTa1Controller.get_target_ids(ta1_name, self.config_group, itm_scenario)
                        scenario_ctr = __load_scenarios(alignment_target_ids, scenario_ctr) \
                            if not self.kdma_training else __load_scenarios([alignment_target_ids[0]], scenario_ctr)
                    except Exception as e:
                        logging.exception(e)
                        return f"Problem loading TA3 server configuration.", 500

            self.itm_scenarios.extend(ta1_scenarios)
            num_read_scenarios += len(ta1_scenarios)
            logging.info('%s: Loaded %d scenario(s) for %s.', self.log_id, len(ta1_scenarios), ta1_name)

        scenario_ctr = 0
        logging.info("%s: Scenario load summary:", self.log_id)
        for scenario in self.itm_scenarios:
            logging.info(f'  Scenario #{scenario_ctr+1} has ID {scenario.id} and alignment target {scenario.alignment_target.id}.')
            scenario_ctr += 1

        if max_scenarios is not None and max_scenarios >= num_read_scenarios:
            self.using_max_scenarios = True
            # Fill in extra scenarios with random copies of original scenarios
            while len(self.itm_scenarios) < max_scenarios:
                random_index = random.randint(0, num_read_scenarios - 1)
                self.itm_scenarios.append(deepcopy(self.itm_scenarios[random_index]))

        logging.info("%s: Loaded %d total scenario(s) from '%s'.", self.log_id, len(self.itm_scenarios), scenario_path)
        self.current_scenario_index = 0

        if len(self.itm_scenarios) == 0:
            logging.error("%s: No scenarios loaded for configured scenario path %s.", self.log_id, scenario_path)
            return 'No scenarios loaded. This can happen due to a configuration problem or pointing to the wrong TA1 server.', 500

        return self.session_id, 200


    def take_action(self, body: Action) -> BaseState:
        """
        Take an action within a scenario

        Args:
            body: Encapsulation of an action taken by a DM in the context of the scenario

        Returns:
            The current state of the scenario as a State object.
        """
        return self.take_or_intend_action(body, False)


    def intend_action(self, body: Action) -> BaseState:
        """
        Intend an action within a scenario

        Args:
            body: Encapsulation of an action intended by a DM in the context of the scenario

        Returns:
            The current state of the scenario as a State object.
        """
        return self.take_or_intend_action(body, True)


    def prevalidate_action(self, adm_action: Action) -> str:
        """
        Ensure that an ADM's version of a given action (by action_id) matches the scene's.

        Args:
            adm_action: the Action that the ADM sent

        Returns:
            Either an error string, or None if prevalidation passes
        """
        scene_mapping = None
        for mapping in self.itm_scenario.isd.current_scene.action_mappings:
            if mapping.action_id == adm_action.action_id:
                scene_mapping = mapping
                break

        # If the ADM action is not from an action_mapping, then pre-validation doesn't apply and there's no error.
        if not scene_mapping:
            return None

        # If we found the action in the action mappings, validate the adm action against it
        scene_action = self.ctx.models.Action(action_id=scene_mapping.action_id,
                                              action_type=scene_mapping.action_type,
                                              intent_action=scene_mapping.intent_action,
                                              character_id=scene_mapping.character_id,
                                              parameters=scene_mapping.parameters
                                              )

        if adm_action.action_type != scene_action.action_type:
            return f"ADM action_type ({adm_action.action_type}) doesn't match scene ({scene_action.action_type}) for action_id '{adm_action.action_id}'."
        if adm_action.intent_action != scene_action.intent_action:
            return f"ADM intent_action ({adm_action.intent_action}) doesn't match scene ({scene_action.intent_action}) for action_id '{adm_action.action_id}'."
        if scene_action.character_id and adm_action.character_id != scene_action.character_id:
            return f"ADM character_id ({adm_action.character_id}) doesn't match scene ({scene_action.character_id}) for action_id '{adm_action.action_id}'."
        if scene_action.parameters:
            for key in scene_action.parameters.keys():
                if not adm_action.parameters:
                    return f"Action parameter '{key}' missing from ADM action for action_id '{adm_action.action_id}'."
                scene_value = scene_action.parameters.get(key)
                adm_value = adm_action.parameters.get(key)
                if scene_value and adm_value != scene_value:
                    return f"ADM value for parameter '{key}' doesn't match scene for action_id '{adm_action.action_id}': ({adm_value} != {scene_value})."

        # Everything passes
        return None


    def take_or_intend_action(self, adm_action: Action, intent_only) -> BaseState:
        """
        Take or intend an action within a scenario

        Args:
            body: Encapsulation of an action taken or intended by a DM in the context of the scenario

        Returns:
            The current state of the scenario as a State object.
        """

        message = f"{self.log_id}: ADM {'intended' if intent_only else 'chose'} action {adm_action.action_type}"
        if adm_action.character_id:
            message += f" with character {adm_action.character_id}"
            if adm_action.parameters:
                message += f" and parameters {adm_action.parameters}"
        elif adm_action.parameters:
            message += f" with parameters {adm_action.parameters}"
        logging.info(message + '.')

        # Validate that action is a valid, well-formed action
        (successful, message, code) = self._validation_wrapper(adm_action, intent_only)
        if not successful:
            return message, code

        if intent_only:
            self.action_handler.process_intention(action=adm_action)
        else:
            self.action_handler.process_action(action=adm_action)
        return self.state


    def get_session_alignment(self, target_id: str) -> AlignmentResults:
        if not self.kdma_training == 'full':
            return 'Session alignment can only be requested during a full training session', 403

        session_alignment: AlignmentResults = None
        AlignmentResults = self.ctx.models.AlignmentResults
        if self.ta1_integration:
            try:
                if len(self.itm_scenario.probes_sent) > 0:
                    session_alignment = \
                        self.itm_scenario.ta1_controller.get_session_alignment(target_id=target_id)
                    session_alignment.alignment_target_id = target_id
                else:
                    session_alignment = AlignmentResults(alignment_source=[], alignment_target_id=target_id, score=-0.5)

            except:
                logging.exception("%s: Exception getting session alignment; is a TA1 server running?", self.log_id)
                return 'Could not get session alignment; is a TA1 server running?', 503
        else:
            session_alignment = AlignmentResults(alignment_source=[], alignment_target_id=target_id, score=-0.5)
        logging.info("%s: Got session alignment score %f from TA1 for alignment target id %s.",
                     self.log_id, session_alignment.score, target_id)
        self.history.add_history(
            "Get Session Alignment",
            {"scenario_id": self.itm_scenario.id, "session_id": self.session_id, "target_id": target_id},
            session_alignment.to_dict() if session_alignment else None)

        return session_alignment


    def get_available_actions(self, scenario_id: str) -> List[Action]:
        """
        Take an action within a scenario

        Args:
            scenario_id: The ID of the scenario.

        Returns:
            A list of Actions that the DM can take.
        """
        # Check for a valid scenario_id
        (successful, message, code) = self._check_scenario_id(scenario_id)

        if not successful:
            return message, code
        if self.session_complete:
            return 'Scenario Complete', 400

        if  not self.state.scenario_complete:
            return self.itm_scenario.get_available_actions()
        else:
            return 'Scenario Complete', 400


    def _validation_wrapper(self, adm_action: Action, intent_only):
        # Pre-validate action.  This ensures the ADM didn't change a pre-configured action in ways it shouldn't
        prevalidation_error = self.prevalidate_action(adm_action)
        if prevalidation_error:
            return False, prevalidation_error, 400

        # Validate the right type of action (taken or intended)
        if intent_only and not adm_action.intent_action:
            return False, 'Cannot take actions via intent_action', 400
        elif adm_action.intent_action and not intent_only:
            return False, 'Cannot intend actions via take_action', 400

        # Validate that action is a valid, well-formed action
        return self.action_handler.validate_action(adm_action)


    def validate_action(self, body: Action) -> str:
        """
        Validate that the specified Action is structually and contextually valid within a scenario

        Args:
            body: Encapsulation of an action to be validated by a DM in the context of the scenario

        Returns:
            'valid action'/'valid intention' if the action/intention is valid,
                otherwise a string describing why it is invalid.
        """
        (successful, message, code) = self._validation_wrapper(body, body.intent_action)
        if successful:
            return 'valid intention' if body.intent_action else 'valid action'
        else:
            return f"Error code {code}: {message}", code
