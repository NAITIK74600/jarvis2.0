"""Centralised management of Jarvis language models (Gemini + NVIDIA NIM fallback)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from langchain_core.language_models.chat_models import BaseChatModel

try:  # Gemini
    from langchain_google_genai import ChatGoogleGenerativeAI
except ImportError:  # pragma: no cover
    ChatGoogleGenerativeAI = None  # type: ignore

try:  # NVIDIA NIM
    from langchain_nvidia_ai_endpoints import ChatNVIDIA
except ImportError:  # pragma: no cover
    ChatNVIDIA = None  # type: ignore


class ProviderUnavailable(RuntimeError):
    """Raised when no LLM provider can be initialised."""


# ── Available model catalogue ────────────────────────────────────────────────
# Models the user can pick from the Web UI dropdown.
# Ordered by recommendation for a JARVIS IoT robot assistant.

NVIDIA_MODELS: Dict[str, str] = {
    # ── Best for JARVIS (fast + tool-calling) ──
    "meta/llama-3.1-70b-instruct":   "Llama 3.1 70B — Best quality, great tool use",
    "meta/llama-3.1-8b-instruct":    "Llama 3.1 8B — Fast & lightweight",
    "meta/llama-3.3-70b-instruct":   "Llama 3.3 70B — Latest Llama, excellent",
    # ── Alternatives ──
    "nvidia/llama-3.1-nemotron-70b-instruct": "Nemotron 70B — NVIDIA optimised",
    "mistralai/mixtral-8x7b-instruct-v0.1":  "Mixtral 8x7B — Strong multi-lingual",
    "mistralai/mistral-large-2-instruct":     "Mistral Large 2 — Premium quality",
    "google/gemma-2-27b-it":                  "Gemma 2 27B — Google open model",
    "microsoft/phi-3-medium-128k-instruct":   "Phi-3 Medium — Microsoft compact",
}

GEMINI_MODELS: Dict[str, str] = {
    "gemini-2.0-flash":    "Gemini 2.0 Flash — Fast & capable",
    "gemini-2.5-flash":    "Gemini 2.5 Flash — Latest flash",
    "gemini-2.5-pro":      "Gemini 2.5 Pro — Highest quality",
}


@dataclass(frozen=True)
class LLMProvider:
    name: str
    client: BaseChatModel
    description: str
    api_key_index: int = 0
    backend: str = "gemini"          # "gemini" or "nvidia"
    model_id: str = ""               # underlying model identifier

    @property
    def speakable_status(self) -> str:
        key_label = f" (Key #{self.api_key_index + 1})" if self.api_key_index > 0 else ""
        return f"Responding with {self.name}{key_label}."


class LLMManager:
    """Manages Gemini + NVIDIA NIM providers with runtime model switching."""

    DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    DEFAULT_NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", "meta/llama-3.1-70b-instruct")

    def __init__(self) -> None:
        self._providers: List[LLMProvider] = []
        self._warnings: List[str] = []
        self._nvidia_api_key: Optional[str] = None
        self._initialise_providers()
        if not self._providers:
            raise ProviderUnavailable(
                "No LLM provider available. Set GOOGLE_API_KEY or NVIDIA_API_KEY in .env."
            )
        self._active: LLMProvider = self._providers[0]

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------
    def _initialise_providers(self) -> None:
        """Load Gemini keys first, then NVIDIA NIM as fallback."""
        self._providers.extend(self._load_all_gemini_keys())
        self._providers.extend(self._load_nvidia_providers())

    def _load_all_gemini_keys(self) -> List[LLMProvider]:
        providers = []
        for i in range(10):
            key_name = "GOOGLE_API_KEY" if i == 0 else f"GOOGLE_API_KEY_{i + 1}"
            api_key = os.getenv(key_name)
            if not api_key or api_key.startswith("your_"):
                continue
            provider = self._create_gemini_provider(api_key, i)
            if provider:
                providers.append(provider)
        if not providers:
            self._warnings.append("No valid GOOGLE_API_KEY found.")
        else:
            self._warnings.append(f"Loaded {len(providers)} Gemini key(s).")
        return providers

    def _create_gemini_provider(self, api_key: str, key_index: int, model: Optional[str] = None) -> Optional[LLMProvider]:
        if ChatGoogleGenerativeAI is None:
            if key_index == 0:
                self._warnings.append("langchain-google-genai missing.")
            return None
        model = model or self.DEFAULT_GEMINI_MODEL
        try:
            client = ChatGoogleGenerativeAI(
                model=model,
                temperature=0.4,
                google_api_key=api_key,
                convert_system_message_to_human=True,
                max_retries=1,
                timeout=8,
            )
            key_label = f" #{key_index + 1}" if key_index > 0 else ""
            return LLMProvider(
                name=f"Gemini{key_label}",
                client=client,
                description=f"Google Gemini '{model}' (Key {key_index + 1})",
                api_key_index=key_index,
                backend="gemini",
                model_id=model,
            )
        except Exception as exc:
            self._warnings.append(f"Gemini key #{key_index + 1} failed: {exc}")
            return None

    def _load_nvidia_providers(self) -> List[LLMProvider]:
        api_key = os.getenv("NVIDIA_API_KEY")
        if not api_key or api_key.startswith("your_") or api_key.startswith("nvapi-placeholder"):
            self._warnings.append("No NVIDIA_API_KEY set — NVIDIA NIM disabled.")
            return []
        self._nvidia_api_key = api_key
        provider = self._create_nvidia_provider(api_key, self.DEFAULT_NVIDIA_MODEL)
        if provider:
            self._warnings.append(f"NVIDIA NIM loaded: {self.DEFAULT_NVIDIA_MODEL}")
            return [provider]
        return []

    def _create_nvidia_provider(self, api_key: str, model: str) -> Optional[LLMProvider]:
        if ChatNVIDIA is None:
            self._warnings.append("langchain-nvidia-ai-endpoints missing.")
            return None
        try:
            client = ChatNVIDIA(
                model=model,
                nvidia_api_key=api_key,
                temperature=0.4,
                max_tokens=150,
                timeout=12,
            )
            return LLMProvider(
                name=f"NVIDIA {model.split('/')[-1]}",
                client=client,
                description=f"NVIDIA NIM '{model}'",
                api_key_index=0,
                backend="nvidia",
                model_id=model,
            )
        except Exception as exc:
            self._warnings.append(f"NVIDIA NIM failed ({model}): {exc}")
            return None

    # ------------------------------------------------------------------
    # Runtime model switching
    # ------------------------------------------------------------------
    def switch_model(self, model_id: str) -> Optional[LLMProvider]:
        """Switch to a different model at runtime. Returns new provider or None."""
        # Check if already loaded
        for p in self._providers:
            if p.model_id == model_id:
                self._active = p
                return p

        # Create new provider on-the-fly
        if model_id in NVIDIA_MODELS:
            if not self._nvidia_api_key:
                return None
            provider = self._create_nvidia_provider(self._nvidia_api_key, model_id)
            if provider:
                self._providers.append(provider)
                self._active = provider
                return provider
        elif model_id in GEMINI_MODELS:
            # Try with first available Gemini key
            for i in range(10):
                key_name = "GOOGLE_API_KEY" if i == 0 else f"GOOGLE_API_KEY_{i + 1}"
                api_key = os.getenv(key_name)
                if api_key and not api_key.startswith("your_"):
                    provider = self._create_gemini_provider(api_key, i, model=model_id)
                    if provider:
                        self._providers.append(provider)
                        self._active = provider
                        return provider
        return None

    def get_available_models(self) -> List[Dict]:
        """Return list of all selectable models for UI dropdown."""
        models = []
        # Gemini models
        has_gemini_key = any(
            os.getenv("GOOGLE_API_KEY" if i == 0 else f"GOOGLE_API_KEY_{i+1}")
            for i in range(10)
        )
        if has_gemini_key and ChatGoogleGenerativeAI is not None:
            for mid, desc in GEMINI_MODELS.items():
                models.append({
                    "id": mid, "name": desc, "backend": "gemini",
                    "active": self._active.model_id == mid,
                })
        # NVIDIA models
        if self._nvidia_api_key and ChatNVIDIA is not None:
            for mid, desc in NVIDIA_MODELS.items():
                models.append({
                    "id": mid, "name": desc, "backend": "nvidia",
                    "active": self._active.model_id == mid,
                })
        return models

    # ------------------------------------------------------------------
    # Public API (unchanged interface)
    # ------------------------------------------------------------------
    @property
    def primary(self) -> LLMProvider:
        return self._providers[0]

    @property
    def providers(self) -> List[LLMProvider]:
        return list(self._providers)

    @property
    def warnings(self) -> List[str]:
        return list(self._warnings)

    def current(self) -> LLMProvider:
        return self._active

    def set_active(self, provider: LLMProvider) -> None:
        if provider not in self._providers:
            raise ValueError("Provider not managed by this LLMManager")
        self._active = provider

    def iter_providers(self, preferred: Optional[LLMProvider] = None) -> Iterable[LLMProvider]:
        """Yield providers in preference order, starting with *preferred* when given."""
        seen: set[int] = set()
        if preferred:
            yield preferred
            seen.add(id(preferred))
        for provider in self._providers:
            if id(provider) not in seen:
                yield provider

    def status_summary(self) -> str:
        active = self._active.name
        total = len(self._providers)
        backends = set(p.backend for p in self._providers)
        parts = []
        if "gemini" in backends:
            gc = sum(1 for p in self._providers if p.backend == "gemini")
            parts.append(f"{gc} Gemini")
        if "nvidia" in backends:
            nc = sum(1 for p in self._providers if p.backend == "nvidia")
            parts.append(f"{nc} NVIDIA")
        return f"Active: {active} ({', '.join(parts)} provider{'s' if total > 1 else ''})"