"""Configuration: bring your own key, free tiers first.

Providers are OpenAI-compatible chat endpoints, so one client
covers Gemini, OpenRouter, OpenAI and local servers. Keys come
from environment variables, never from files in the repo.

Free routes that work today:
- Gemini: GEMINI_API_KEY, model gemini-2.5-flash-lite
- OpenRouter: OPENROUTER_API_KEY, any :free vision model
"""

import os
from dataclasses import dataclass

PROVIDERS = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "env_key": "GEMINI_API_KEY",
        "default_model": "gemini-2.5-flash-lite",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        "default_model": "google/gemini-2.0-flash-exp:free",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "env_key": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
    },
}


@dataclass
class Config:
    provider: str = "gemini"
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    # Observer: how often to check the screen for changes.
    observe_interval_s: float = 1.0
    # Screenshot sent to the model is downscaled to this width.
    # Smaller is faster and cheaper; 1024 is enough for element
    # targeting because clicks use the element table, not pixels.
    screenshot_width: int = 1024
    jpeg_quality: int = 70
    # Actions at or above this risk always ask the human.
    confirm_risk: str = "high"

    @classmethod
    def from_env(cls, provider=None):
        provider = provider or os.environ.get("OPENDIVE_PROVIDER",
                                              "gemini")
        if provider not in PROVIDERS:
            raise ValueError("provider must be one of %s"
                             % sorted(PROVIDERS))
        spec = PROVIDERS[provider]
        return cls(
            provider=provider,
            model=os.environ.get("OPENDIVE_MODEL",
                                 spec["default_model"]),
            api_key=os.environ.get(spec["env_key"], ""),
            base_url=os.environ.get("OPENDIVE_BASE_URL",
                                    spec["base_url"]),
        )

    def ready(self):
        return bool(self.api_key)
