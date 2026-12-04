import numpy as np
import string

from rlbot.flat import GamePacket, RespawnTimeMutator
from rlbot.managers import Script
from rlbot_flatbuffers import MatchPhase, ScoringRuleMutator, TextHAlign, DebugRendering
from rlbot_flatbuffers.rlbot_flatbuffers import TextVAlign

from scenario import CarStateModel, PhysicsModel, BallStateModel, Vec3, RotatorModel, ScenarioModel
from input_management.hotkey_binding_menu import HotkeyBindingMenu
from input_management.custom_hotkey_manager import CustomHotkeyManager, HotkeyAction
from input_management.keyboard_backend import create_keyboard_backend
# Import our new modular components
from dojo_state import DojoState, GymMode, ScenarioPhase, RacePhase, CarIndex, CUSTOM_SELECTION_LIST, CUSTOM_MODES
from game_modes import ScenarioMode, RaceMode
from ui_renderer import UIRenderer
from menu import MenuRenderer, UIElement
from scenario_gen import OffensiveMode, DefensiveMode
import constants
import modifier
import utils
from race_record import RaceRecord, RaceRecords, get_race_records
from custom_playlist import CustomPlaylistManager
from playlist import PlaylistRegistry, PlayerRole
from custom_scenario import CustomScenario, get_custom_scenarios


class Dojo(Script):
    """
    Dojo training application for RLBot.
    
    A modular training system with multiple game modes:
    - Scenario-based training with offensive and defensive modes
    - Race mode for speed training
    - Custom sandbox mode for creating scenarios
    - Menu system for easy configuration
    """
    
    def __init__(self, keyboard_backend=None):
        super().__init__("SmoothRik/RLDojo")

        # Keyboard API: the `keyboard` module on Windows, the Xwayland listener on Linux.
        # Created in initialize() unless injected.
        self.keyboard = keyboard_backend
        self._cleaned_up = False
        
        # Initialize core components
        self.game_state = DojoState()
        self.ui_renderer = None  # Will be initialized after renderer is available
        
        # Game modes
        self.scenario_mode = None
        self.race_mode = None
        self.current_mode: ScenarioMode | RaceMode = None
        
        # Menu system
        self.menu_renderer = None
        self.preset_mode_menu = None
        self.race_mode_menu = None
        self.playlist_menu = None
        
        # Custom playlist manager
        self.custom_playlist_manager = None
        self.playlist_registry = None  # Will be initialized after game interface is available
        
        # Internal state
        self.rlbot_game_state = None

        # Hotkey management
        self.binding_menu_manager: HotkeyBindingMenu = None
        self.hotkey_manager: CustomHotkeyManager = None

    def initialize(self):
        # Find human info
        self.game_state.human_team = self.match_config.player_configurations[-1].team
        print("Human team:", self.game_state.human_team)

        # Setup renderer like it used to be in v4
        self.renderer.set_resolution(1920, 1080)
        self._game_interface.renderer = self.renderer
        self.update_rendering_status(True)   # Indicate that this script must be rendering to work

        # Initialize UI renderer
        self.ui_renderer = UIRenderer(self.renderer, self.game_state)

        # Initialize custom playlist manager and playlist registry
        self.custom_playlist_manager = CustomPlaylistManager(renderer=self.renderer,
                                                             main_menu_renderer=self.menu_renderer)
        self.playlist_registry = PlaylistRegistry(self.renderer)
        self.playlist_registry.set_custom_playlist_manager(self.custom_playlist_manager)

        # Initialize game modes
        self.scenario_mode = ScenarioMode(self.game_state, self._game_interface)
        self.race_mode = RaceMode(self.game_state, self._game_interface)
        self.current_mode = self.scenario_mode

        # Set up custom playlist manager with scenario mode
        self.scenario_mode.set_playlist_registry(self.playlist_registry)

        # Set up custom hotkey binding system
        if self.keyboard is None:
            self.keyboard = create_keyboard_backend()
        self.hotkey_manager = CustomHotkeyManager(keyboard_backend=self.keyboard)
        self.hotkey_manager.load()  # Load all user defined bindings
        self._setup_custom_hotkey_handlers()
        self.hotkey_manager.register_bindings()
        self.binding_menu_manager = HotkeyBindingMenu(renderer=self.renderer,
                                                      main_menu_renderer=self.menu_renderer,
                                                      hotkey_manager=self.hotkey_manager)

        # Initialize menu system
        self._setup_menus()
        self.binding_menu_manager.main_menu_renderer = self.menu_renderer
        self.custom_playlist_manager.main_menu_renderer = self.menu_renderer

        # Set up keyboard handlers
        self._setup_keyboard_handlers()

        # Set initial pause time
        self.game_state.pause_time = constants.DEFAULT_PAUSE_TIME

    def handle_packet(self, packet: GamePacket):
        self.renderer.begin_rendering()
        if len(packet.players) != 2 or packet.players[-1].is_bot:  # Note: Human is always last index
            self.renderer.draw_string_2d("Dojo error: Expected 2 players (1 human + 1 bot)!", 860, 300, 2,
                                         self.renderer.red, h_align=TextHAlign.Center, v_align=TextVAlign.Center)
        elif self.match_config.enable_rendering != DebugRendering.AlwaysOff:
            print("Dojo error: Requires debug rendering!")

        if len(packet.balls) == 0 or packet.match_info.match_phase not in [MatchPhase.Active, MatchPhase.Kickoff]:
            self.renderer.end_rendering()
            return

        # Update game state
        self._update_game_state(packet)

        if not self.game_state.dojo_components_initialized:
            # HotkeyManager is initialized asynchronously to (preferably) avoid blocking the main thread.
            self.game_state.dojo_components_initialized = (self.hotkey_manager is None
                                                           or self.hotkey_manager.is_initialized())

        # Update current game mode
        if self.current_mode:
            self.current_mode.update(packet)

        # Render UI
        self._render_ui()
        self.renderer.end_rendering()

    def _update_game_state(self, packet: GamePacket):
        """Update the game state with packet information"""
        self.game_state.cur_time = packet.match_info.seconds_elapsed
        self.game_state.ticks += 1
        # self.game_state.paused = packet.game_info.paused
        self.game_state.paused = False
        
        # Check for disable goal reset mutator on first tick
        if self.game_state.ticks == 1:
            if self.match_config.mutators.respawn_time == RespawnTimeMutator.DisableGoalReset or self.match_config.mutators.scoring_rule == ScoringRuleMutator.Disabled:
                self.game_state.disable_goal_reset = True

        # Check if goal was scored this tick
        self.game_state.team_that_scored_last_tick = None
        if self.game_state.score_blue_prev < packet.teams[0].score:
            self.game_state.team_that_scored_last_tick = 0
        elif self.game_state.score_blue_prev < packet.teams[1].score:
            self.game_state.team_that_scored_last_tick = 1
    
    def _setup_menus(self):
        """Set up all menu systems"""
        # Main menu
        self.menu_renderer = MenuRenderer(self.renderer)
        self.menu_renderer.is_root = True
        self.menu_renderer.add_element(UIElement('Main Menu', header=True))
        self.menu_renderer.add_element(UIElement('Reset Score', function=self._clear_score))
        self.menu_renderer.add_element(UIElement('Freeze Scenario', function=self._toggle_freeze_scenario))

        # Preset mode menu
        self.preset_mode_menu = MenuRenderer(self.renderer, columns=3)
        self.preset_mode_menu.add_element(UIElement('Offensive Mode', header=True), column=0)
        for mode in OffensiveMode:
            self.preset_mode_menu.add_element(
                UIElement(mode.name, function=self._select_offensive_mode, function_args=mode, chooseable=True),
                column=0
            )
        self.preset_mode_menu.add_element(UIElement('Defensive Mode', header=True), column=1)
        for mode in DefensiveMode:
            self.preset_mode_menu.add_element(
                UIElement(mode.name, function=self._select_defensive_mode, function_args=mode, chooseable=True),
                column=1
            )
        # Third column for player role
        self.preset_mode_menu.add_element(UIElement('Player Role', header=True), column=2)
        self.preset_mode_menu.add_element(UIElement('Offense', function=self._set_player_role, function_args=PlayerRole.OFFENSE, chooseable=True), column=2)
        self.preset_mode_menu.add_element(UIElement('Defense', function=self._set_player_role, function_args=PlayerRole.DEFENSE, chooseable=True), column=2)
        self.preset_mode_menu.add_element(UIElement('', header=True), column=2)  # Spacer
        self.preset_mode_menu.add_element(UIElement('Confirm Scenario', function=self._handle_back), column=2)
        self.menu_renderer.add_element(UIElement('Load Preset Scenario', submenu=self.preset_mode_menu))

        # Custom scenario selection menu
        custom_scenario_selection_menu = self.create_custom_scenario_selection_menu()
        self.menu_renderer.add_element(UIElement('Load Custom Scenario', submenu=custom_scenario_selection_menu, submenu_refresh_function=self.create_custom_scenario_selection_menu))

        # Playlist menu
        self.playlist_menu = self.create_playlist_menu()
        self.menu_renderer.add_element(UIElement('Select Playlist', submenu=self.playlist_menu, submenu_refresh_function=self.create_playlist_menu))

        # Custom playlist creation menu
        if self.custom_playlist_manager:
            custom_playlist_menu = self.custom_playlist_manager.create_playlist_creation_menu()
            self.menu_renderer.add_element(UIElement('Create Custom Playlist', submenu=custom_playlist_menu))

        # Custom scenario creation menu
        self.custom_scenario_creation_menu = MenuRenderer(self.renderer, columns=1, render_function=self._render_custom_sandbox_ui, disable_menu_render=True)
        self.custom_scenario_creation_menu.add_element(UIElement('Create Custom Scenario', header=True))
        custom_scenario_starting_point_menu = self.create_custom_scenario_starting_point_menu()
        self.menu_renderer.add_element(UIElement('Create Custom Scenario', submenu=custom_scenario_starting_point_menu, submenu_refresh_function=self.create_custom_scenario_starting_point_menu))

        # Race mode menu
        self.race_mode_menu = MenuRenderer(self.renderer)
        self.race_mode_menu.add_element(UIElement('Number of Trials', header=True))
        for option in constants.DEFAULT_TRIAL_OPTIONS:
            self.race_mode_menu.add_element(
                UIElement(str(option), function=self._set_race_mode, function_args=option)
            )
        self.menu_renderer.add_element(UIElement('Race Mode', submenu=self.race_mode_menu))

        # Hotkey manager menu
        if self.binding_menu_manager:
            binding_menu = self.binding_menu_manager.create_menu_elements()
            self.menu_renderer.add_element(UIElement('Manage Hotkeys', submenu=binding_menu))

    def _next_scenario(self):
        """Move to the next scenario"""
        self.game_state.manual_reset_requested = True

    def _toggle_timeout(self):
        """Toggle the timeout"""
        self.game_state.enable_timeouts = not self.game_state.enable_timeouts

    def _setup_custom_hotkey_handlers(self):
        if self.hotkey_manager:
            self.hotkey_manager.set_action_callback(action=HotkeyAction.RESET_SHOT, callback=self._next_scenario)
            self.hotkey_manager.set_action_callback(action=HotkeyAction.TOGGLE_FREEZE_SCENARIO, callback=self._toggle_freeze_scenario)
            self.hotkey_manager.set_action_callback(action=HotkeyAction.TOGGLE_TIMEOUT, callback=self._toggle_timeout)

    def _setup_keyboard_handlers(self):
        """Set up all keyboard hotkeys"""
        self.keyboard.add_hotkey('m', self._toggle_menu)
        self.keyboard.add_hotkey('left', self._handle_left)
        self.keyboard.add_hotkey('right', self._handle_right)
        self.keyboard.add_hotkey('down', self._handle_down)
        self.keyboard.add_hotkey('up', self._handle_up)
        self.keyboard.add_hotkey('tab', self._handle_tab)
        self.keyboard.add_hotkey('b', self._handle_back)
        self.keyboard.add_hotkey('enter', self._enter_handler)
        self.keyboard.add_hotkey('1', self._handle_custom_trial)

        # For all other letters, submit the letter as a text input
        for letter in string.ascii_lowercase:
            self._add_hotkey_with_arg(letter, self._handle_text_input, letter)
            
        # Also allow underscores and dashes in text input
        self._add_hotkey_with_arg('_', self._handle_text_input, '_')
        self._add_hotkey_with_arg('-', self._handle_text_input, '-')
        
        # Allow backspace in text input
        self.keyboard.add_hotkey('backspace', self._handle_backspace)
        
    ### Keyboard handler utilities
    def _add_hotkey_with_arg(self, hotkey, function, function_args):
        def wrapper():
            function(function_args)
        self.keyboard.add_hotkey(hotkey, wrapper)

    ### Keyboard handlers
    def _enter_handler(self):
        """Handle enter key"""
        if self.menu_renderer.is_in_text_input_mode():
            self._complete_text_input()
        elif self.game_state.is_in_custom_mode():
            self._next_custom_step()
        else:
            self._enter_menu_element()

    def _enter_menu_element(self):
        """Enter the currently selected menu element"""
        if self.menu_renderer.is_in_text_input_mode():
            return
        
        self.menu_renderer.enter_element()

    def _complete_text_input(self):
        """Complete text input"""
        if not self.menu_renderer.is_in_text_input_mode():
            return
        
        self.menu_renderer.complete_text_input()
        self.menu_renderer.handle_back_key()
        
    def _handle_tab(self):
        """Handle tab key -- if in custom mode, cycle through the custom selection list"""
        if self.menu_renderer.is_in_text_input_mode():
            return
        if self.game_state.is_in_custom_mode():
            self._custom_cycle_selection()

    def _handle_left(self):
        """Handle left arrow key"""
        if self.game_state.is_in_custom_mode():
            self._custom_left_handler()
        else:
            self.menu_renderer.move_to_prev_column()

    def _handle_right(self):
        """Handle right arrow key"""
        if self.game_state.is_in_custom_mode():
            self._custom_right_handler()
        else:
            self.menu_renderer.move_to_next_column()

    def _handle_down(self):
        """Handle down arrow key"""
        if self.game_state.is_in_custom_mode():
            self._custom_down_handler()
        else:
            self.menu_renderer.select_next_element()

    def _handle_up(self):
        """Handle up arrow key"""
        if self.game_state.is_in_custom_mode():
            self._custom_up_handler()
        else:
            self.menu_renderer.select_last_element()

    def _handle_back(self):
        """Handle back key - either for menu navigation or custom mode"""
        # If in text input mode, no-op
        if self.menu_renderer.is_in_text_input_mode():
            return
        
        if self.game_state.is_in_custom_mode():
            self._prev_custom_step()
        else:
            self.menu_renderer.handle_back_key()
            
    def _handle_custom_trial(self):
        """Handle custom trial key"""
        self.game_state.game_phase = ScenarioPhase.CUSTOM_TRIAL
        self.current_mode = self.scenario_mode
            
    def _custom_cycle_selection(self):
        """Cycle through the custom selection list"""
        if self.game_state.custom_selection_index < len(CUSTOM_SELECTION_LIST) - 1:
            self.game_state.custom_selection_index += 1
        else:
            self.game_state.custom_selection_index = 0
            
        self.game_state.custom_leftright_selection = CUSTOM_SELECTION_LIST[self.game_state.custom_selection_index][0]
        self.game_state.custom_updown_selection = CUSTOM_SELECTION_LIST[self.game_state.custom_selection_index][1]

    def _handle_backspace(self):
        """Handle backspace in text input"""
        if self.game_state.is_in_custom_mode():
            self._prev_custom_step()
        else:
            if not self.menu_renderer.is_in_text_input_mode():
                return
        
        self.menu_renderer.handle_text_backspace()

    def _handle_text_input(self, key):
        """Handle text input if in text input mode"""
        if not self.menu_renderer.is_in_text_input_mode():
            return
        
        self.menu_renderer.handle_text_input(key)
        
    def _render_custom_sandbox_ui(self):
        """Render the custom sandbox UI"""
        
        if self.game_state.game_phase not in CUSTOM_MODES:
            self.renderer.clear_render_group("custom")
            return
        
        # Determine object name
        object_name = ""
        if self.game_state.game_phase == ScenarioPhase.CUSTOM_OFFENSE:
            object_name = "Offensive Car"
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_BALL:
            object_name = "Ball"
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_DEFENSE:
            object_name = "Defensive Car"
        
        # Instruction text
        text = f"""Custom Mode Sandbox: {object_name}
[tab] cycle movement parameters
[enter] next object [offensive car -> ball -> defensive car]
[backspace] previous object
[1] try scenario"""
        
        # Main instruction box
        self.renderer.draw_rect_2d(
            constants.CUSTOM_MODE_MENU_START_X, constants.CUSTOM_MODE_MENU_START_Y,
            constants.CUSTOM_MODE_MENU_WIDTH, constants.CUSTOM_MODE_MENU_HEIGHT,
            self.renderer.black
        )
        self.renderer.draw_string_2d(
            text, constants.CUSTOM_MODE_MENU_START_X, constants.CUSTOM_MODE_MENU_START_Y,
            1, self.renderer.white
        )
        
        # Controls box
        controls_start_y = constants.CUSTOM_MODE_MENU_START_Y + constants.CUSTOM_MODE_MENU_HEIGHT + 100
        self.renderer.draw_rect_2d(
            constants.CUSTOM_MODE_MENU_START_X, controls_start_y,
            constants.CONTROLS_MENU_WIDTH, constants.CONTROLS_MENU_HEIGHT,
            self.renderer.black
        )
        
        controls_text = f"""Controls (use arrow keys)
                ^ +{self.game_state.custom_updown_selection.name}
        -{self.game_state.custom_leftright_selection.name}<            >+{self.game_state.custom_leftright_selection.name}
                v -{self.game_state.custom_updown_selection.name}"""
        
        self.renderer.draw_string_2d(
            controls_text, constants.CUSTOM_MODE_MENU_START_X, controls_start_y,
            1, self.renderer.white
        )
        
        # Render velocity vectors
        self.ui_renderer.render_velocity_vectors(self.current_mode.get_scenario())

    def _render_ui(self):
        """Render all UI elements"""
        if self.ui_renderer:
            # Render main UI
            self.ui_renderer.render_main_ui()
            
            # Render custom sandbox UI if in custom mode
            if self.game_state.is_in_custom_mode():
                # self.ui_renderer.render_custom_sandbox_ui(self.current_mode.get_scenario())
                pass
            
            # Render menu if in menu mode
            if self.game_state.game_phase in [ScenarioPhase.MENU, RacePhase.MENU, 
                                              ScenarioPhase.CUSTOM_OFFENSE, ScenarioPhase.CUSTOM_BALL, ScenarioPhase.CUSTOM_DEFENSE]:
                self.menu_renderer.render_menu()
            elif self.game_state.game_phase == ScenarioPhase.CUSTOM_NAMING:
                self.menu_renderer.render_menu()
            else:
                self.menu_renderer.dont_render_menu()
    
    # Menu action handlers
    def _clear_score(self):
        """Clear both human and bot scores"""
        self.game_state.clear_score()
    
    
    def _toggle_freeze_scenario(self):
        """Toggle scenario freezing"""
        self.game_state.toggle_freeze_scenario()
        
    def _set_custom_scenario_name(self, name):
        """Set the custom scenario name"""
        if self.game_state.game_phase == ScenarioPhase.CUSTOM_NAMING:
            self.game_state.custom_scenario_name = name
            
            # Get the current game state and record it to file
            scenario = self.current_mode.get_scenario()
            custom_scenario = CustomScenario(name=name, scenario=scenario)
            custom_scenario.save()

            self.scenario_mode.set_custom_scenario(custom_scenario)
            self.game_state.game_phase = ScenarioPhase.SETUP
            self.current_mode = self.scenario_mode
            self.current_mode.clear_playlist()
            self.current_mode._set_next_game_state()
    
    def _select_offensive_mode(self, mode):
        """Select offensive mode"""
        print(f"Selecting offensive mode: {mode}")
        self.game_state.offensive_mode = mode
        if self.game_state.game_phase != ScenarioPhase.MENU:
            self.game_state.game_phase = ScenarioPhase.SETUP
        self.current_mode = self.scenario_mode
        self.game_state.gym_mode = GymMode.SCENARIO
        self.current_mode.clear_playlist()
        self.current_mode._set_next_game_state()

    
    def _select_defensive_mode(self, mode):
        """Select defensive mode"""
        print(f"Selecting defensive mode: {mode}")
        self.game_state.defensive_mode = mode
        if self.game_state.game_phase != ScenarioPhase.MENU:
            self.game_state.game_phase = ScenarioPhase.SETUP
        self.current_mode = self.scenario_mode
        self.game_state.gym_mode = GymMode.SCENARIO
        self.current_mode.clear_playlist()
        self.current_mode._set_next_game_state()
            
    def _set_player_role(self, role):
        """Set the player role"""
        if role == PlayerRole.OFFENSE:
            self.game_state.human_offense = True
        else:
            self.game_state.human_offense = False
        self.current_mode = self.scenario_mode
        self.game_state.gym_mode = GymMode.SCENARIO
        self.current_mode.clear_playlist()
        self.current_mode._set_next_game_state()
    
    def _set_race_mode(self, trials):
        """Set race mode with specified number of trials"""
        print(f"Setting race mode with {trials} trials")
        self.game_state.gym_mode = GymMode.RACE
        self.game_state.game_phase = RacePhase.INIT
        self.game_state.num_trials = trials
        self.game_state.race_mode_records = get_race_records()
        
        # Switch to race mode
        if self.current_mode:
            self.current_mode.cleanup()
        self.current_mode = self.race_mode
    
    def _toggle_menu(self):
        """Toggle menu visibility"""
        if self.game_state.gym_mode == GymMode.RACE:
            if self.game_state.game_phase == RacePhase.MENU:
                self.game_state.game_phase = RacePhase.EXITING_MENU
            else:
                self.game_state.game_phase = RacePhase.MENU
        elif self.game_state.gym_mode == GymMode.SCENARIO:
            if self.game_state.game_phase == ScenarioPhase.MENU:
                self.game_state.game_phase = ScenarioPhase.EXITING_MENU
            else:
                self.game_state.game_phase = ScenarioPhase.MENU
    
    # Custom mode handlers
    def _custom_down_handler(self):
        """Handle down input in custom mode"""
        object_to_modify = self._get_custom_object_to_modify()
        if not object_to_modify:
            return
        
        if self.game_state.custom_updown_selection.name == 'Y':
            modifier.modify_object_y(object_to_modify, -100)
        elif self.game_state.custom_updown_selection.name == 'Z':
            modifier.modify_object_z(object_to_modify, -100)
        elif self.game_state.custom_updown_selection.name == 'PITCH':
            modifier.modify_pitch(object_to_modify, increase=True)
        elif self.game_state.custom_updown_selection.name == 'VELOCITY':
            modifier.modify_velocity(object_to_modify, -0.1)
        
        # Update the game state
        self.current_mode.apply_scenario()
    
    def _custom_up_handler(self):
        """Handle up input in custom mode"""
        object_to_modify = self._get_custom_object_to_modify()
        if not object_to_modify:
            return
        
        if self.game_state.custom_updown_selection.name == 'Y':
            modifier.modify_object_y(object_to_modify, 100)
        elif self.game_state.custom_updown_selection.name == 'Z':
            modifier.modify_object_z(object_to_modify, 100)
        elif self.game_state.custom_updown_selection.name == 'PITCH':
            modifier.modify_pitch(object_to_modify, increase=False)
        elif self.game_state.custom_updown_selection.name == 'VELOCITY':
            modifier.modify_velocity(object_to_modify, 0.1)
        
        # Update the game state
        self.current_mode.apply_scenario()
    
    def _custom_left_handler(self):
        """Handle left input in custom mode"""
        object_to_modify = self._get_custom_object_to_modify()
        if not object_to_modify:
            return
        
        if self.game_state.custom_leftright_selection.name == 'X':
            modifier.modify_object_x(object_to_modify, 50)
        elif self.game_state.custom_leftright_selection.name == 'YAW':
            modifier.modify_yaw(object_to_modify, increase=False)
        elif self.game_state.custom_leftright_selection.name == 'ROLL':
            modifier.modify_roll(object_to_modify, increase=False)
        elif self.game_state.custom_leftright_selection.name == 'BOOST':
            modifier.modify_boost(object_to_modify, increase=False)
        
        # Update the game state
        self.current_mode.apply_scenario()
    
    def _custom_right_handler(self):
        """Handle right input in custom mode"""
        object_to_modify = self._get_custom_object_to_modify()
        if not object_to_modify:
            return
        
        if self.game_state.custom_leftright_selection.name == 'X':
            modifier.modify_object_x(object_to_modify, -50)
        elif self.game_state.custom_leftright_selection.name == 'YAW':
            modifier.modify_yaw(object_to_modify, increase=True)
        elif self.game_state.custom_leftright_selection.name == 'ROLL':
            modifier.modify_roll(object_to_modify, increase=True)
        elif self.game_state.custom_leftright_selection.name == 'BOOST':
            modifier.modify_boost(object_to_modify, increase=True)
        
        # Update the game state
        self.current_mode.apply_scenario()
    
    def _get_custom_object_to_modify(self):
        """Get the object to modify based on current custom phase"""
        scenario = self.current_mode.get_scenario()
        
        if not scenario:
            return None
        
        if self.game_state.game_phase == ScenarioPhase.CUSTOM_OFFENSE:
            return scenario.offensive_car_state
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_BALL:
            return scenario.ball_state
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_DEFENSE:
            return scenario.defensive_car_state
        return None
    
    def _next_custom_step(self):
        """Move to next step in custom mode creation"""
        if self.game_state.game_phase == ScenarioPhase.CUSTOM_OFFENSE:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_BALL
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_BALL:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_DEFENSE
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_DEFENSE:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_NAMING
            self.menu_renderer.render_text_input_menu(self._set_custom_scenario_name)
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_NAMING:
            # Save the custom scenario
            scenario = self.current_mode.get_scenario()
            self.game_state.scenario_history.append(scenario)
            self.game_state.freeze_scenario_index = len(self.game_state.scenario_history) - 1
            self.game_state.game_phase = ScenarioPhase.MENU
    
    def _prev_custom_step(self):
        """Move to previous step in custom mode creation"""
        if self.game_state.game_phase == ScenarioPhase.CUSTOM_OFFENSE:
            self.game_state.game_phase = ScenarioPhase.MENU
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_BALL:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_OFFENSE
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_DEFENSE:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_BALL
        elif self.game_state.game_phase == ScenarioPhase.CUSTOM_NAMING:
            self.game_state.game_phase = ScenarioPhase.CUSTOM_DEFENSE

    def create_custom_scenario_selection_menu(self):
        """Create custom scenario creation submenu"""
        custom_scenarios = get_custom_scenarios()
        
        custom_scenario_selection_menu = MenuRenderer(self.renderer, columns=1)
        custom_scenario_selection_menu.add_element(UIElement("Select Custom Scenario", header=True))
        for scenario_name in custom_scenarios:
            custom_scenario_selection_menu.add_element(UIElement(scenario_name, function=self.load_custom_scenario, function_args=scenario_name))
        return custom_scenario_selection_menu
        
    def create_custom_scenario_starting_point_menu(self):
        """Create custom scenario starting point submenu"""
        custom_scenarios = get_custom_scenarios()
        
        custom_scenario_selection_menu = MenuRenderer(self.renderer, columns=1)
        custom_scenario_selection_menu.add_element(UIElement("Select Custom Scenario", header=True))
        custom_scenario_selection_menu.add_element(UIElement("From Scratch", function=self._set_from_scratch_scenario, submenu=self.custom_scenario_creation_menu))
        for scenario_name in custom_scenarios:
            custom_scenario_selection_menu.add_element(UIElement(scenario_name, function=self._start_from_custom_scenario, function_args=scenario_name, submenu=self.custom_scenario_creation_menu))
        return custom_scenario_selection_menu
        
    def _start_from_custom_scenario(self, scenario_name):
        """Start from a custom scenario"""
        print(f"Starting from custom scenario: {scenario_name}")
        try:
            custom_scenario = CustomScenario.load(scenario_name)
            self.scenario_mode.scenario = custom_scenario.scenario
            self._game_interface.send_msg(custom_scenario.scenario.to_rlbot_desired(self.game_state.human_offense))
            self.game_state.game_phase = ScenarioPhase.CUSTOM_OFFENSE
        except FileNotFoundError:
            print(f"Failed to load custom scenario called '{scenario_name}'")
        
    def _set_from_scratch_scenario(self):
        # Setup a blank scenario with player on offense
        # Set up initial car positions

        # Spawn the player car in the middle of the map toward their net
        player_car_state = CarStateModel(
            physics=PhysicsModel(
                location=Vec3(0, -600, 17),
                velocity=Vec3(0, 0, 0),
                rotation=RotatorModel(yaw=np.pi/2, pitch=0, roll=0)
            ),
            boost_amount=44
        )
        
        # Place the bot toward their net facing the middle
        bot_car_state = CarStateModel(
            physics=PhysicsModel(
                location=Vec3(0, 600, 17),
                velocity=Vec3(0, 0, 0),
                rotation=RotatorModel(yaw=-np.pi/2, pitch=0, roll=0)
            ),
            boost_amount=44
        )
        
        # Spawn the ball in the middle of the map
        ball_state = BallStateModel(
            physics=PhysicsModel(
                location=Vec3(0, 0, 200),
                velocity=Vec3(0, 0, 50)
            )
        )

        self.scenario_mode.scenario = ScenarioModel(
            offensive_team=self.game_state.human_team,
            offensive_car_state=player_car_state,
            defensive_car_state=bot_car_state,
            ball_state=ball_state,
        )
        self.game_state.human_offense = True
        self._game_interface.send_msg(self.scenario_mode.scenario.to_rlbot_desired(self.game_state.human_offense))
        self.game_state.game_phase = ScenarioPhase.CUSTOM_OFFENSE
        
    def load_custom_scenario(self, scenario_name):
        """Load a custom scenario"""
        try:
            custom_scenario = CustomScenario.load(scenario_name)
            self.scenario_mode.set_custom_scenario(custom_scenario)
            self.game_state.game_phase = ScenarioPhase.SETUP
            self.current_mode = self.scenario_mode
            self.current_mode.clear_playlist()
        except FileNotFoundError:
            print(f"Failed to load custom scenario called '{scenario_name}'")

    def create_playlist_menu(self):
        """Create playlist selection submenu"""
        # Refresh custom playlists to include any newly created ones
        self.playlist_registry.refresh_custom_playlists()
        
        playlist_menu = MenuRenderer(self.renderer, columns=1)
        playlist_menu.add_element(UIElement("Select Playlist", header=True))
        
        # Add each playlist as a menu option
        for playlist_name in self.playlist_registry.list_playlists():
            # print(f"Playlist name: {playlist_name}")
            # print(f"Retrieved playlist: {self.playlist_registry.get_playlist(playlist_name)}")
            playlist = self.playlist_registry.get_playlist(playlist_name)
            playlist_menu.add_element(UIElement(
                f"{playlist.name}",
                function=self.set_playlist,
                function_args=playlist_name
            ))
        
        return playlist_menu
    
    def set_playlist(self, playlist_name):
        """Set the active playlist and return to game"""
        print(f"Setting playlist: {playlist_name}")
        self.scenario_mode.set_playlist(playlist_name)
        self.game_state.gym_mode = GymMode.SCENARIO
        self.game_state.game_phase = ScenarioPhase.SETUP
        
        # Switch to scenario mode if not already
        if self.current_mode != self.scenario_mode:
            if self.current_mode:
                self.current_mode.cleanup()
            self.current_mode = self.scenario_mode

    def retire(self):
        """Called by rlbot when the script shuts down"""
        self.cleanup()

    def cleanup(self):
        """Clean up keyboard handlers. Safe to call more than once."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        if self.keyboard is not None:
            self.keyboard.unhook_all()
        if self.hotkey_manager:
            self.hotkey_manager.stop()


# Entry point
if __name__ == "__main__":
    script = None
    try:
        script = Dojo()
        script.run()
    except KeyboardInterrupt:
        # Try to force cleanup of pygame and threads to prevent hanging on exit
        if script:
            script.cleanup()
