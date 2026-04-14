"""Greeting manager for Jarvis.

Generates human-like greeting scripts that coordinate spoken lines,
LCD display text, and status prompts. Designed to run lightweight so it
can be imported during startup without delaying the UI.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import random
from typing import List, Optional


@dataclass
class GreetingScript:
    """Container describing what Jarvis should say and show."""

    speech_lines: List[str] = field(default_factory=list)
    display_lines: List[str] = field(default_factory=list)
    status_line: str = "Ready for your commands."
    log_line: Optional[str] = None

    def speech_text(self) -> str:
        """Join speech lines into a single utterance."""
        return " ".join(line.strip() for line in self.speech_lines if line.strip())


class GreetingManager:
    """Builds varied greetings based on time of day and persona hints."""

    def __init__(self, user_name: str = "Sir", location_hint: str = "control room") -> None:
        self.user_name = user_name or "Sir"
        self.location_hint = location_hint or "control room"

    def _time_bucket(self) -> str:
        hour = datetime.now().hour
        if 5 <= hour < 12:
            return "morning"
        if 12 <= hour < 17:
            return "afternoon"
        if 17 <= hour < 22:
            return "evening"
        return "night"

    def _intro_line(self) -> str:
        bucket = self._time_bucket()
        if bucket == "morning":
            opening_options = [
                f"Good morning, {self.user_name}. Rise and shine — JARVIS is online.",
                f"Morning, {self.user_name}. All systems powered up and at your command.",
                f"Good morning, {self.user_name}. Another day, another mission.",
            ]
        elif bucket == "afternoon":
            opening_options = [
                f"Good afternoon, {self.user_name}. JARVIS reporting for duty.",
                f"Afternoon, {self.user_name}. Systems are green across the board.",
                f"Good afternoon, {self.user_name}. Back online and ready to assist.",
            ]
        elif bucket == "evening":
            opening_options = [
                f"Good evening, {self.user_name}. JARVIS is fully operational.",
                f"Evening, {self.user_name}. All protocols are active.",
                f"Good evening, {self.user_name}. Standing by for your directives.",
            ]
        else:
            opening_options = [
                f"Burning the midnight oil, {self.user_name}? JARVIS is wide awake.",
                f"Late night session, {self.user_name}. All systems nominal.",
                f"Night mode active, {self.user_name}. JARVIS at your service.",
            ]
        return random.choice(opening_options)

    def _status_line(self, system_status: Optional[str]) -> str:
        if system_status:
            return system_status
        status_options = [
            "Sensors are calibrated. Motors responding. Display is live.",
            "All subsystems initialized. Running full diagnostics — everything checks out.",
            "Hardware diagnostics complete. Sensors, servos, and communications — all green.",
        ]
        return random.choice(status_options)

    def _ready_prompt(self) -> str:
        prompts = [
            "What's the mission today, Sir?",
            "Awaiting your command.",
            "What shall we tackle first?",
            "Your move, Sir.",
        ]
        return random.choice(prompts)

    def _display_lines(self, bucket: str) -> List[str]:
        top = "J.A.R.V.I.S."
        bottom_options = [
            "Systems Online",
            f"Good {bucket.title()}!",
            "Ready Sir!",
        ]
        bottom = random.choice(bottom_options)
        # Ensure 16 character max per LCD row.
        return [top[:16], bottom[:16]]

    def build_startup_greeting(self, system_status: Optional[str] = None) -> GreetingScript:
        bucket = self._time_bucket()
        intro = self._intro_line()
        status_line = self._status_line(system_status)
        prompt = self._ready_prompt()

        speech_lines = [
            intro,
            status_line,
            prompt,
        ]

        log_line = f"{intro} {status_line} {prompt}".strip()
        display_lines = self._display_lines(bucket)

        return GreetingScript(
            speech_lines=speech_lines,
            display_lines=display_lines,
            status_line=f"Ready for instructions ({bucket}).",
            log_line=log_line,
        )

    def build_interactive_greeting(self) -> GreetingScript:
        bucket = self._time_bucket()
        intro = self._intro_line()
        followups = [
            "Would you like a status briefing or shall we start patrol?",
            "Do you want me to scan the area or fetch today's schedule?",
            "Shall I prepare the room summary or go straight to tasks?",
        ]
        follow = random.choice(followups)

        speech_lines = [intro, follow]
        log_line = f"{intro} {follow}".strip()
        display_lines = self._display_lines(bucket)

        return GreetingScript(
            speech_lines=speech_lines,
            display_lines=display_lines,
            status_line=f"Awaiting direction ({bucket}).",
            log_line=log_line,
        )