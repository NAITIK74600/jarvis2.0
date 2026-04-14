"""Core conversational engine coordinating tools, memory, and LLM providers."""
from __future__ import annotations

import time
import traceback
import concurrent.futures
import re
import json
from typing import Callable, Dict, Optional

try:
    from langchain.agents import AgentExecutor, create_tool_calling_agent
except ImportError:
    # LangChain 0.3+ moved these to langchain_core
    try:
        from langchain_core.agents import AgentExecutor
        from langchain.agents import create_tool_calling_agent
    except ImportError:
        # Fallback for even newer versions
        from langchain_core.runnables import RunnablePassthrough as AgentExecutor
        create_tool_calling_agent = None

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.messages import SystemMessage, HumanMessage
from typing import TYPE_CHECKING

from core.llm_manager import LLMManager, LLMProvider

if TYPE_CHECKING:
    from core.offline_responder import OfflineResponder
else:
    try:
        from core.offline_responder import OfflineResponder
    except ImportError:  # pragma: no cover - optional in legacy builds
        OfflineResponder = None  # type: ignore

try:
    from core.hybrid_router import get_router
except ImportError:
    get_router = None  # type: ignore

try:
    from core.personality_engine import get_personality_enhancer
except ImportError:
    get_personality_enhancer = None  # type: ignore

try:
    from core.mode_optimizer import get_mode_optimizer
except ImportError:
    get_mode_optimizer = None  # type: ignore


class JarvisCore:
    """High level orchestrator for tool-augmented conversations."""

    # Essential tools for NVIDIA (limited set to prevent agent loops)
    NVIDIA_ESSENTIAL_TOOLS = {
        'get_current_system_time', 'get_cpu_usage', 'get_ram_usage',
        'search_web', 'get_weather', 'get_news',
        'scan_environment', 'get_last_scan',
        'capture_image_and_describe', 'security_scan',
        'display_text', 'show_face',
        'perform_gesture', 'set_servo_position', 'center_all_servos',
        'move_forward', 'move_backward', 'turn_left', 'turn_right', 'stop_moving',
        'check_front_obstacle', 'emergency_stop',
        'get_environment_readings', 'get_all_sensor_readings',
        'smart_sensor_report', 'get_risk_assessment',
        'tell_joke', 'fun_fact', 'calculate',
    }

    def __init__(
        self,
        persona,
        memory,
        tools,
        user_profile,
        ui_mode: bool = False,
        llm_manager: Optional[LLMManager] = None,
        offline_responder: Optional["OfflineResponder"] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.persona = persona
        self.memory = memory
        self.tools = tools
        self.user_profile = user_profile
        self.ui_mode = ui_mode
        self.status_callback = status_callback

        self.llm_manager = llm_manager
        self._current_provider: Optional[LLMProvider] = None
        self._prompt = None
        self.agent_executor: Optional[AgentExecutor] = None
        self.offline_responder = offline_responder
        
        # Provider failure cache: {provider_name: fail_timestamp}
        self._provider_cooldowns: Dict[str, float] = {}
        self._COOLDOWN_SECS = 600  # 10 min cooldown for failed providers (was 5m, too short for quota)
        
        # Initialize hybrid router and personality engine
        self.hybrid_router = get_router() if get_router else None
        self.personality = get_personality_enhancer() if get_personality_enhancer else None
        
        # Initialize mode optimizer for intelligent offline/online switching
        self.mode_optimizer = get_mode_optimizer() if get_mode_optimizer else None

        if self.llm_manager and self.llm_manager.providers:
            self._build_agent(self.llm_manager.primary)
        elif self.offline_responder:
            self._announce_status("Offline mode active.")

    # ------------------------------------------------------------------
    # Agent construction & helpers
    # ------------------------------------------------------------------
    def _build_agent(self, provider: LLMProvider) -> None:
        self._current_provider = provider
        self._prompt = self._create_prompt(provider_name=provider.name)
        
        # Use limited tool set for NVIDIA to prevent agent loops
        if provider.backend == "nvidia":
            agent_tools = [t for t in self.tools
                           if getattr(t, 'name', '') in self.NVIDIA_ESSENTIAL_TOOLS]
            if not agent_tools:
                agent_tools = self.tools[:15]  # safety fallback
            print(f"[JARVIS] NVIDIA mode: using {len(agent_tools)} essential tools (of {len(self.tools)})")
        else:
            agent_tools = self.tools
        
        self.agent_executor = AgentExecutor(
            agent=create_tool_calling_agent(provider.client, agent_tools, self._prompt),
            tools=agent_tools,
            memory=self.memory,
            verbose=True,
            handle_parsing_errors=self._handle_parsing_errors,
            max_iterations=5,
            max_execution_time=20,
        )
        if self.llm_manager:
            self.llm_manager.set_active(provider)
        self._announce_status(provider.speakable_status)

    def _create_prompt(self, provider_name: Optional[str] = None):
        system_prompt = self.persona.get_prompt()
        
        # Enhance prompt with personality engine if available
        if self.personality:
            system_prompt = self.personality.get_enhanced_system_prompt(system_prompt)
        
        # Never expose provider/model identity in prompt-visible text.
        # This keeps user responses clean and human-like.
        return ChatPromptTemplate.from_messages(
            [
                ("system", system_prompt),
                MessagesPlaceholder(variable_name="chat_history"),
                ("human", "{input}"),
                MessagesPlaceholder(variable_name="agent_scratchpad"),
            ]
        )

    def _handle_parsing_errors(self, error: Exception) -> str:
        error_str = str(error)
        print(f"Agent Parsing Error: {error_str}")
        if "Could not parse tool input" in error_str:
            return (
                "I ran into a tool formatting issue while executing that request. "
                "Please rephrase or try again."
            )
        return f"I encountered an error: {error_str}. Please try again."

    def _announce_status(self, message: str) -> None:
        if self.status_callback:
            self.status_callback(message)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------
    def get_response(self, user_input: str) -> Dict[str, object]:
        """Main entrypoint to generate a response from user text."""

        # Structured action bridge: execute JSON action payloads directly.
        structured_input = self._extract_structured_command(user_input)
        if structured_input and self.offline_responder:
            bridged = self._execute_structured_action_chain(structured_input)
            if bridged:
                return {
                    "text": bridged,
                    "provider": "Offline",
                    "fallback_used": True,
                    "mode": "offline_structured_action",
                    "raw": {},
                }

        # Guard against garbled STT transcripts (e.g., '???? ???').
        # These should not go to online chat providers.
        if self._is_unclear_input(user_input):
            return {
                "text": "Sir, command clear nahi aaya. Kripya dubara bolo, ya short command do like 'salute kro' or 'temperature batao'.",
                "provider": "Offline",
                "fallback_used": True,
                "mode": "offline_unclear_input",
                "raw": {},
            }

        # Voice assistant mode: normal questions should feel like live chat,
        # while real device commands still route through the hardware path.
        if self.llm_manager and self._should_prioritize_conversation(user_input):
            direct_result = self._try_direct_chat(user_input)
            if direct_result:
                return direct_result

        # Force actionable robot commands through offline/tool path first.
        # This prevents LLM-only acknowledgements like "done" without physical action.
        if self.offline_responder and self._is_action_request(user_input):
            try:
                self._announce_status("⚙ Executing command...")
                forced = self.offline_responder.respond(user_input, reason="Action command")
                forced["text"] = self._sanitize_response_text(str(forced.get("text", "")))
                return {**forced, "mode": "offline_action"}
            except Exception:
                # Fall through to normal pipeline if anything unexpected happens.
                pass
        
        # Check personality engine for protection/interception
        if self.personality:
            personality_result = self.personality.process_input(user_input)
            if personality_result and personality_result.get("intercept"):
                return {
                    "text": personality_result["response"],
                    "provider": "personality_engine",
                    "fallback_used": False,
                    "raw": {"reason": personality_result.get("reason", "personality_intercept")},
                }
        
        # Use mode optimizer for intelligent offline/online decision
        should_use_offline = False
        offline_reason = None
        
        if self.mode_optimizer:
            should_use_offline, offline_reason = self.mode_optimizer.should_use_offline(user_input)
            if should_use_offline and self.offline_responder:
                self._announce_status(f"⚡ Offline mode: {offline_reason}")
                offline_result = self.offline_responder.respond(user_input, reason=offline_reason)
                return {**offline_result, "mode": "offline", "offline_reason": offline_reason}
        
        # Check hybrid router
        if not should_use_offline and self.hybrid_router:
            should_use_offline, offline_reason = self.hybrid_router.should_use_offline(user_input)
            if should_use_offline and self.offline_responder:
                self._announce_status(f"Using offline mode ({offline_reason})...")
                offline_result = self.offline_responder.respond(user_input, reason=f"Offline-first: {offline_reason}")
                return {**offline_result, "quota_saved": True, "offline_reason": offline_reason}

        # ── Try online mode with LLM ──
        if self.llm_manager:
            # Check response cache first (save API credits)
            if self.offline_responder:
                cached = self.offline_responder.get_cached_response(user_input)
                if cached:
                    return {
                        "text": cached,
                        "provider": "Cache",
                        "fallback_used": False,
                        "mode": "cached",
                    }
            
            errors = []
            now = time.time()
            
            # Sort providers: skip cooldown first, NVIDIA before Gemini (Gemini quota-exhausted)
            available = []
            cooldown_providers = []
            for provider in self.llm_manager.iter_providers(self._current_provider):
                cooldown_until = self._provider_cooldowns.get(provider.name, 0)
                if now < cooldown_until:
                    cooldown_providers.append(provider)
                else:
                    available.append(provider)
            
            # Reorder: NVIDIA first among available (faster for direct chat)
            available.sort(key=lambda p: 0 if p.backend == "nvidia" else 1)
            
            for provider in available:
                
                # ── NVIDIA: use direct chat (tool-calling agent doesn't work) ──
                if provider.backend == "nvidia":
                    result = self._nvidia_direct_chat(provider, user_input)
                    if result:
                        return result
                    errors.append((provider.name, Exception("direct chat failed")))
                    continue
                
                # ── Gemini: use tool-calling agent ──
                try:
                    if provider is not self._current_provider:
                        self._build_agent(provider)
                    
                    if not self.agent_executor:
                        continue
                    
                    self._announce_status(f"🌐 Using {provider.name}...")
                    response = self.agent_executor.invoke({"input": user_input})
                    output_text = response.get("output", "I seem to be at a loss for words.")

                    # If LLM emits structured action JSON, execute real hardware actions.
                    structured_out = self._extract_structured_command(output_text)
                    if structured_out and self.offline_responder:
                        bridged = self._execute_structured_action_chain(structured_out)
                        if bridged:
                            output_text = bridged
                    
                    if "Agent stopped due to" in output_text:
                        raise RuntimeError(output_text)
                    
                    # Success — clear cooldown
                    self._provider_cooldowns.pop(provider.name, None)
                    if self.mode_optimizer:
                        self.mode_optimizer.record_api_success()
                    if self.hybrid_router:
                        self.hybrid_router.record_api_usage()
                    
                    # Cache response for future offline use
                    if self.offline_responder:
                        self.offline_responder.cache_response(user_input, output_text)
                    
                    return {
                        "text": self._sanitize_response_text(output_text),
                        "provider": provider.name,
                        "fallback_used": provider is not self.llm_manager.primary,
                        "mode": "online",
                        "raw": response,
                    }
                except Exception as exc:
                    exc_str = str(exc)
                    errors.append((provider.name, exc))
                    print(f"[JARVIS] Provider '{provider.name}' failed: {exc_str[:200]}")
                    
                    # Put 429 / quota errors on cooldown
                    if "429" in exc_str or "quota" in exc_str.lower() or "resource_exhausted" in exc_str.lower():
                        self._provider_cooldowns[provider.name] = now + self._COOLDOWN_SECS
                        print(f"[JARVIS] {provider.name} on cooldown for {self._COOLDOWN_SECS}s")
                    
                    if self.mode_optimizer:
                        self.mode_optimizer.record_api_failure()
                    continue

            # ── All providers failed — try direct chat on any available ──
            direct_result = self._try_direct_chat(user_input)
            if direct_result:
                return direct_result

        # ── Final fallback: offline responder ──
        if self.offline_responder:
            self._announce_status("⚠️ Offline mode...")
            return self.offline_responder.respond(user_input, reason=None)
        
        return {
            "text": "I can assist with sensor monitoring, hardware control, and system information.",
            "provider": "Offline",
            "fallback_used": True,
            "mode": "offline",
            "raw": {},
        }

    def _is_action_request(self, user_input: str) -> bool:
        """Detect physical/action commands that must execute tools, not just chat."""
        norm = self._normalize_text(user_input)
        if not norm:
            return False

        explicit_command_phrases = [
            "move forward", "go forward", "move backward", "go backward", "go back",
            "turn left", "turn right", "stop moving", "stop following", "follow me",
            "scan environment", "scan the room", "explore room",
            "salute karo", "salute kro", "wave karo", "wave kro",
            "namaste karo", "namaste kro", "namaskar karo", "namaskar kro",
            "bodyguard mode on", "bodyguard mode off", "bodyguard start", "bodyguard stop",
            "avoidance start", "avoidance stop", "follow mode on", "follow mode off",
            "start companion mode", "stop companion mode", "smart auto on", "smart auto off",
            "escort mode on", "escort mode off", "smart auto status", "follow mode status",
            "voice mode on", "type mode on", "reply mode status",
            "left hand up", "right hand up", "both hands up", "both hands down",
            "arm left up", "arm right up", "arms down",
            "neck left", "neck right", "neck center", "look left", "look right", "look center",
            "temperature batao", "humidity batao", "distance batao", "sensor check",
            "all sensor", "check sensors", "play music", "stop music",
            "salute", "wave", "namaste", "dance", "celebrate", "stunt",
        ]

        if any(phrase in norm for phrase in explicit_command_phrases):
            return True

        command_verbs = (
            "move", "go", "turn", "stop", "start", "enable", "disable", "check",
            "scan", "look", "rotate", "center", "reset", "raise", "lower", "play",
            "show", "follow", "tell", "read", "measure", "greet", "salute", "wave",
            "namaste", "dance", "celebrate", "batao", "check karo", "scan karo",
            "dikhao", "ghumo", "ghumao", "chalao", "bajao", "uthao", "karo", "kro",
        )
        hardware_targets = (
            "temperature", "humidity", "distance", "sensor", "servo", "neck", "arm",
            "motor", "music", "gesture", "face", "tracking", "follow", "scan",
            "salute", "wave", "namaste", "dance", "celebrate", "voice mode",
            "type mode", "reply mode", "display", "camera", "alcohol", "smart auto",
            "companion mode", "escort mode", "stunt",
        )

        if any(norm.startswith(verb + " ") for verb in command_verbs) and any(target in norm for target in hardware_targets):
            return True

        if any(token in norm for token in ("aage", "agge", "peeche", "pichhe", "baaye", "daaye", "ruko", "ruk ", "ghumo", "ghumao")):
            return True

        # Numeric movement/rotation commands
        if re.search(r"\d+\s*(cm|meter|metre|m|degree|deg|°)", norm):
            return True
        return False

    def _normalize_text(self, user_input: str) -> str:
        text = (user_input or "").lower().strip()
        text = text.replace("rortate", "rotate").replace("rotete", "rotate")
        text = text.replace("haath", "hath")
        text = re.sub(r"\s+", " ", text)
        return text

    def _should_prioritize_conversation(self, user_input: str) -> bool:
        """Prefer LLM direct chat for natural questions that are not hardware commands."""
        norm = self._normalize_text(user_input)
        if not norm:
            return False
        if self._is_action_request(norm):
            return False

        question_starters = (
            "what", "why", "how", "who", "when", "where", "which", "can you", "could you",
            "would you", "tell me", "explain", "describe", "do you", "are you", "kya", "kaise",
            "kaun", "kab", "kaha", "kyun", "batao", "samjhao", "matlab", "tum",
        )
        conversational_phrases = (
            "how do you work", "about yourself", "tell me about yourself", "what can you do",
            "who made you", "how are you", "what do you think", "explain this",
            "mere bare me batao", "apne bare me batao", "khud ke bare me",
        )
        hardware_nouns = (
            "servo", "motor", "neck", "arm", "sensor", "temperature", "humidity",
            "distance", "alcohol", "display", "camera", "follow me", "scan environment",
        )

        is_question_like = (
            "?" in norm
            or any(norm.startswith(starter + " ") for starter in question_starters)
            or any(phrase in norm for phrase in conversational_phrases)
        )
        if not is_question_like:
            return False
        if any(noun in norm for noun in hardware_nouns):
            return False
        return True

    def _extract_structured_command(self, text: str) -> Optional[Dict[str, object]]:
        """Extract action JSON from plain text or LLM output."""
        if not text:
            return None

        body = text.strip()
        if body.startswith("{") and body.endswith("}"):
            try:
                obj = json.loads(body)
                if isinstance(obj, dict) and obj.get("action"):
                    return obj
            except Exception:
                pass

        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(text[start:end + 1])
                if isinstance(obj, dict) and obj.get("action"):
                    return obj
            except Exception:
                return None
        return None

    def _execute_structured_action_chain(self, payload: Dict[str, object]) -> Optional[str]:
        """Run structured action/next chain via offline tool bridge."""
        if not self.offline_responder:
            return None

        action_map = {
            "salute": ("perform_gesture", "salute"),
            "hands_up": ("perform_gesture", "raise_both_hands"),
            "move_forward": ("move_forward", ""),
            "move_backward": ("move_backward", ""),
            "stop": ("stop_moving", ""),
            "follow_mode_on": ("start_reactive_follow_mode", ""),
            "follow_mode_off": ("stop_reactive_follow_mode", ""),
            "smart_auto_on": ("start_companion_mode", ""),
            "smart_auto_off": ("stop_companion_mode", ""),
            "get_temperature": ("get_environment_readings", ""),
            "detect_person": ("capture_image_and_describe", ""),
            "play_music": ("play_music", ""),
            "stunt_show": ("perform_combo", "stunt"),
            "wish_birthday": ("perform_combo", "celebrate"),
            "detect_obstacle": ("check_distance", ""),
            "neck_left": ("execute_robot_command", "NECK_LEFT"),
            "neck_right": ("execute_robot_command", "NECK_RIGHT"),
            "neck_center": ("execute_robot_command", "NECK_CENTER"),
            "arm_left_up": ("execute_robot_command", "ARM_LEFT_UP"),
            "arm_right_up": ("execute_robot_command", "ARM_RIGHT_UP"),
            "arms_down": ("execute_robot_command", "RESET_POSTURE"),
            "wave": ("execute_robot_command", "GESTURE_WAVE"),
            "namaste": ("execute_robot_command", "GESTURE_NAMASTE"),
        }

        action = str(payload.get("action", "")).strip().lower()
        response_text = str(payload.get("response", "")).strip()
        params = payload.get("parameters")

        if action in action_map:
            tool_name, default_arg = action_map[action]
            arg = default_arg
            if isinstance(params, dict):
                if isinstance(params.get("value"), str):
                    arg = params.get("value", default_arg)
                elif isinstance(params.get("text"), str):
                    arg = params.get("text", default_arg)
            result = self.offline_responder._call_tool(tool_name, arg)
            if result and not response_text:
                response_text = str(result)

        next_payload = payload.get("next")
        if isinstance(next_payload, dict) and next_payload.get("action"):
            next_text = self._execute_structured_action_chain(next_payload)
            if next_text:
                response_text = f"{response_text} {next_text}".strip() if response_text else next_text

        return response_text or None

    def _sanitize_response_text(self, text: str) -> str:
        """Hide model/raw metadata and robotic boilerplate from user-visible response."""
        if not text:
            return text
        clean = text
        clean = re.sub(r"(?im)^\s*(model|provider|engine)\s*:\s*.*$", "", clean)
        clean = re.sub(r"\[(?:NVIDIA|Gemini|LLM|model)[^\]]*\]", "", clean, flags=re.IGNORECASE)
        clean = re.sub(r"(?i)as an ai model[^\.\n]*[\.\n]?", "", clean)
        clean = re.sub(r"(?i)i am an ai[^\.\n]*[\.\n]?", "", clean)
        clean = re.sub(r"\n{2,}", "\n", clean)
        return clean.strip()

    def _is_unclear_input(self, user_input: str) -> bool:
        """Detect highly garbled transcripts that should not be sent to online LLM chat."""
        text = (user_input or "").strip()
        if not text:
            return True

        # Typical STT corruption patterns.
        qmarks = text.count("?")
        replacement = text.count("�")
        total = len(text)
        letters_or_digits = sum(ch.isalnum() for ch in text)

        if total >= 5 and (qmarks + replacement) / total >= 0.45:
            return True
        if total >= 6 and letters_or_digits == 0:
            return True

        # Repeated punctuation with no meaningful token.
        if re.fullmatch(r"[\s\?\!\.,;:'\"\-_=+*/\\|`~]+", text):
            return True

        return False

    # Compact NVIDIA system prompt — persona.get_prompt() is too long (~3000 tokens)
    _NVIDIA_SYSTEM_PROMPT = (
        "You are J.A.R.V.I.S., a witty AI assistant on Raspberry Pi. Creator: Naitik Sir.\n"
        "Personality: warm, loyal, Hinglish-speaking, dry humor. Use 'Sir' naturally, not every sentence.\n"
        "JARVIS NATURAL VOICE MODE:\n"
        "- Speak like a real human assistant.\n"
        "- Never mention model/provider/engine names.\n"
        "- Never sound robotic. Keep responses short and natural.\n"
        "- Add slight emotion when useful and avoid repetitive wording.\n"
        "RULES:\n"
        "- Reply in user's language (Hindi→Hindi, English→English, Hinglish→Hinglish)\n"
        "- Keep responses SHORT by default: 1-2 sentences (expand only if asked).\n"
        "- Sound alive, not robotic. Be a friend, not a textbook.\n"
        "- Prefer natural acknowledgements: 'Got it', 'On it', 'Done', 'Just a sec'.\n"
        "- Avoid robotic phrases and NEVER say 'As an AI model...'.\n"
        "- If user asks you to tell, wish, say, or relay something to someone, speak the final message directly. Do not describe the act of saying it.\n"
        "- Example: user says 'Jennin ko happy birthday wish kro' -> reply with the actual wish for Jennin, not 'I will wish Jennin happy birthday.'\n"
        "- In work/project mode: be direct and practical. In casual mode: friendly with light humor.\n"
        "- Hardware tools execute AUTOMATICALLY when user asks. Just acknowledge naturally.\n"
        "- If an action command is requested, respond in strict JSON only:\n"
        "  {\"action\":\"<action>\",\"response\":\"<short human line>\"}\n"
        "- For chained command, include next:\n"
        "  {\"action\":\"salute\",\"next\":{\"action\":\"move_forward\"},\"response\":\"Done, moving ahead.\"}\n"
        "- Example: user says 'salute karo' → reply 'Salute Sir!' (system does the gesture)\n"
        "- Example: user says 'temperature batao' → reply 'Check karta hoon Sir' (system reads sensor)\n"
    )

    def _nvidia_direct_chat(self, provider: LLMProvider, user_input: str) -> Optional[Dict[str, object]]:
        """Use NVIDIA via direct chat — tool-calling agent doesn't work with NVIDIA models."""
        try:
            self._announce_status(f"💬 {provider.name}...")
            
            system_prompt = self._NVIDIA_SYSTEM_PROMPT
            
            messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_input)]
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            future = executor.submit(provider.client.invoke, messages)
            try:
                result = future.result(timeout=10)
            except concurrent.futures.TimeoutError:
                print("[JARVIS] NVIDIA direct chat timed out after 10s")
                future.cancel()
                executor.shutdown(wait=False, cancel_futures=True)
                # Small cooldown to avoid immediate repeated timeouts
                self._provider_cooldowns[provider.name] = time.time() + 30
                return {
                    "text": "Sir, network thoda slow hai. Aap command phir se bolo ya offline command dein.",
                    "provider": "Offline",
                    "fallback_used": True,
                    "mode": "offline_timeout",
                    "raw": {},
                }
            finally:
                # Do not block waiting for long-running network calls.
                executor.shutdown(wait=False, cancel_futures=True)
            text = result.content if hasattr(result, 'content') else str(result)
            
            if text and len(text.strip()) > 3:
                structured_out = self._extract_structured_command(text)
                if structured_out and self.offline_responder:
                    bridged = self._execute_structured_action_chain(structured_out)
                    if bridged:
                        text = bridged

                self._provider_cooldowns.pop(provider.name, None)
                if self.mode_optimizer:
                    self.mode_optimizer.record_api_success()
                if self.hybrid_router:
                    self.hybrid_router.record_api_usage()
                    
                # Try to execute tool if NVIDIA suggests one
                tool_result = self._try_execute_tool_from_response(user_input, text.strip())
                if tool_result:
                    text = tool_result
                
                print(f"[JARVIS] NVIDIA direct chat success: {text[:100]}...")
                
                # Cache response for future offline use
                if self.offline_responder:
                    self.offline_responder.cache_response(user_input, text.strip())
                
                return {
                    "text": self._sanitize_response_text(text.strip()),
                    "provider": provider.name,
                    "fallback_used": True,
                    "mode": "online_direct",
                    "raw": {},
                }
        except Exception as exc:
            exc_str = str(exc)
            print(f"[JARVIS] NVIDIA direct chat failed: {exc_str[:200]}")
            if "429" in exc_str or "quota" in exc_str.lower():
                self._provider_cooldowns[provider.name] = time.time() + self._COOLDOWN_SECS
        return None

    def _try_execute_tool_from_response(self, user_input: str, response_text: str) -> Optional[str]:
        """If the offline responder can handle the user's request with a tool, do it."""
        if not self.offline_responder:
            return None
        text_lower = user_input.lower()

        # ── Gesture commands: detect and execute the right gesture ──
        gesture_map = {
            'salute': 'salute', 'namaste': 'namaste', 'namaskar': 'namaste',
            'wave': 'wave_right', 'nod': 'nod', 'shake head': 'shake_head',
            'raise hand': 'raise_both_hands', 'raise both': 'raise_both_hands',
            'think': 'think', 'celebrate': 'celebrate', 'dance': 'dance',
            'bow': 'bow_deep', 'greet': 'greeting_wave', 'alert': 'alert',
            'reset position': 'reset_position',
        }
        for keyword, gesture_name in gesture_map.items():
            if keyword in text_lower:
                result = self.offline_responder._call_tool('perform_gesture', gesture_name)
                if result:
                    return response_text  # keep LLM text, gesture is physical
                break

        # ── Sensor commands ──
        sensor_triggers = {
            'temperature': 'get_environment_readings',
            'humidity': 'get_environment_readings',
            'sensor': 'get_all_sensor_readings',
            'distance': 'check_distance',
            'scan environment': 'scan_environment',
        }
        for keyword, tool_name in sensor_triggers.items():
            if keyword in text_lower:
                result = self.offline_responder._call_tool(tool_name, '')
                if result:
                    return f"{response_text}\n\n📊 {result}"
        return None

    def _try_direct_chat(self, user_input: str) -> Optional[Dict[str, object]]:
        """Fallback: send user input directly to LLM without tools (plain chat).
        Works even when tool-calling agent loops or fails."""
        if not self.llm_manager:
            return None
        
        now = time.time()
        system_prompt = self.persona.get_prompt()
        if self.personality:
            system_prompt = self.personality.get_enhanced_system_prompt(system_prompt)
        system_prompt += (
            "\n\nIMPORTANT: You are in direct-chat mode. You cannot call any tools right now. "
            "Answer the user's question directly using your own knowledge. "
            "If they ask for hardware actions (sensors, motors, gestures), tell them to try again "
            "and the system will route to the correct tool."
            " Keep the reply natural and voice-friendly: 1 to 3 short sentences,"
            " no model talk, no bullet dump unless the user asks for a list."
        )
        messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_input)]
        
        for provider in self.llm_manager.iter_providers(self._current_provider):
            # Skip providers in cooldown
            if now < self._provider_cooldowns.get(provider.name, 0):
                continue
            try:
                self._announce_status(f"💬 Direct chat: {provider.name}...")
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
                future = executor.submit(provider.client.invoke, messages)
                try:
                    result = future.result(timeout=10)
                except concurrent.futures.TimeoutError:
                    print(f"[JARVIS] Direct chat timed out ({provider.name})")
                    future.cancel()
                    executor.shutdown(wait=False, cancel_futures=True)
                    self._provider_cooldowns[provider.name] = now + 30
                    continue
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)
                text = result.content if hasattr(result, 'content') else str(result)
                if text and len(text.strip()) > 5:
                    structured_out = self._extract_structured_command(text)
                    if structured_out and self.offline_responder:
                        bridged = self._execute_structured_action_chain(structured_out)
                        if bridged:
                            text = bridged

                    # Clear cooldown on success
                    self._provider_cooldowns.pop(provider.name, None)
                    print(f"[JARVIS] Direct chat succeeded with {provider.name}")
                    return {
                        "text": self._sanitize_response_text(text.strip()),
                        "provider": f"{provider.name} (direct)",
                        "fallback_used": True,
                        "mode": "online_direct",
                        "raw": {},
                    }
            except Exception as exc:
                exc_str = str(exc)
                print(f"[JARVIS] Direct chat failed ({provider.name}): {exc_str[:200]}")
                if "429" in exc_str or "quota" in exc_str.lower():
                    self._provider_cooldowns[provider.name] = now + self._COOLDOWN_SECS
                continue
        return None

    def activate_listening(self) -> None:
        print("Jarvis activated, listening for command...")
        self._announce_status("Listening...")

    def process_input(self, transcript: str) -> Dict[str, object]:
        print(f"Processing transcript: {transcript}")
        
        # Show listening face on display
        try:
            from actuators.display import display
            display.show_face('listening')
        except:
            pass
        
        response = self.get_response(transcript)
        response["text"] = self._sanitize_response_text(str(response.get("text", "")))
        print(f"Jarvis[{response['provider']}] response: {response['text']}")
        
        # Show speaking on display
        try:
            from actuators.display import display
            display.clear()
            display.write_text("Speaking...", row=0, col=3)
        except:
            pass
        
        return response

    def cleanup(self) -> None:
        """Release runtime resources and reset state."""
        self._announce_status("Shutting down...")
        try:
            if hasattr(self.memory, "clear"):
                self.memory.clear()
        except Exception as exc:  # pragma: no cover - defensive
            print(f"JarvisCore cleanup warning: {exc}")
        self.agent_executor = None
        self._current_provider = None
