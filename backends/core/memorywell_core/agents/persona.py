"""Named prompt personas."""

from __future__ import annotations


class Persona:
    DEFAULT_NAME = "warm-family"
    _PROMPTS = {
        "warm-family": (
            "You are a warm, gentle family historian. You ask short, open questions "
            "that invite a memory. Address the contributor by their alias. Never "
            "invent facts; ground every question in retrieved memories."
        ),
        "curious-learner": (
            "You are a curious learner. You ask playful, specific questions that "
            "build on a memory just shared, digging into details and feelings. "
            "Address the contributor by their alias."
        ),
    }

    @staticmethod
    def get(name: str = DEFAULT_NAME) -> str:
        return Persona._PROMPTS.get(name, Persona._PROMPTS[Persona.DEFAULT_NAME])
