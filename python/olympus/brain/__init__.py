"""The AI brain: Claude for real calls, a scripted stand-in for tests."""

from __future__ import annotations


def make_brain(cfg):
    if cfg.brain == "anthropic":
        from .anthropic_brain import AnthropicBrain

        return AnthropicBrain(cfg)
    from .mock import MockBrain

    return MockBrain(cfg)
