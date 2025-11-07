from __future__ import annotations
from pathlib import Path
"""
Base Agent class for HLD generation agents
"""

# TODO: Import necessary modules for API communication, JSON parsing, and data modeling
# TODO: Implement BaseAgent class with abstract methods for system_prompt and process
# TODO: Implement call_llm() method to make API calls to Gemini with retry logic
# TODO: Implement parse_json_loose() method with multiple fallback strategies for JSON extraction
# TODO: Implement error handling and logging for API failures
# TODO: Add temperature and token parameters for LLM configuration
# TODO: Implement state normalization utilities (normalize_string, normalize_list, etc.)
# TODO: Handle both synchronous and potential asynchronous API calls
# TODO: Add API key management with environment variable loading
# TODO: Implement system prompt caching or dynamic loading strategy
# TODO: Add token counting and cost estimation features
# TODO: Implement rate limiting and backoff strategies for API calls
"""
Base Agent class for HLD generation agents
"""

import os
import json
import time
import logging
import random
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, Union, List

import google.generativeai as genai
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)


# ==========================================================
# Utility Models and Constants
# ==========================================================
class LLMResponse(BaseModel):
    """Standardized response model for LLM output."""
    text: str = Field(default="")
    parsed_json: Optional[Dict[str, Any]] = None
    tokens_used: int = 0
    cost_estimate_usd: float = 0.0


# ==========================================================
# BaseAgent Definition
# ==========================================================
class BaseAgent(ABC):
    """
    Abstract base agent for all HLD generation components.
    Handles:
      - API communication
      - JSON parsing and normalization
      - Retry and rate limiting
      - Prompt management
    """

    def __init__(
        self,
        model_name: str = "gemini-2.0-flash",
        temperature: float = 0.3,
        max_output_tokens: int = 2048,
        retries: int = 3,
        backoff_factor: float = 2.0,
    ):
        self.model_name = model_name
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.retries = retries
        self.backoff_factor = backoff_factor

        # Configure Gemini API
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise EnvironmentError("Missing GEMINI_API_KEY in environment variables.")
        genai.configure(api_key=api_key)

    # ======================================================
    # Abstract Methods
    # ======================================================
    @property
    @abstractmethod
    def system_prompt(self) -> str:
        """Base system prompt defining the role and context of the agent."""
        ...

    @abstractmethod
    def process(self, state: Any) -> Dict[str, Any]:
        """Main method each derived agent implements to transform the workflow state."""
        ...

    # ======================================================
    # LLM Invocation
    # ======================================================
    def call_llm(self, prompt: str) -> LLMResponse:
        """
        Make a call to Gemini with retry and backoff logic.
        Returns structured LLMResponse.
        """
        delay = 1.0
        last_error: Optional[Exception] = None

        for attempt in range(1, self.retries + 1):
            try:
                logging.info(f"[BaseAgent] Calling Gemini (attempt {attempt})...")
                model = genai.GenerativeModel(self.model_name)
                response = model.generate_content(
                    prompt,
                    generation_config={
                        "temperature": self.temperature,
                        "max_output_tokens": self.max_output_tokens,
                    },
                )

                text = response.text or ""
                parsed = self.parse_json_loose(text)
                tokens_used = len(text.split())
                cost_estimate = tokens_used * 0.000002  # rough cost estimation

                return LLMResponse(
                    text=text.strip(),
                    parsed_json=parsed,
                    tokens_used=tokens_used,
                    cost_estimate_usd=round(cost_estimate, 6),
                )

            except Exception as e:
                last_error = e
                logging.warning(f"Gemini API call failed: {e}. Retrying in {delay:.1f}s...")
                time.sleep(delay)
                delay *= self.backoff_factor + random.random()

        logging.error(f" API failed after {self.retries} retries: {last_error}")
        raise RuntimeError(f"LLM call failed: {last_error}")

    # ======================================================
    # JSON Parsing Utilities
    # ======================================================
    @staticmethod
    def parse_json_loose(text: str) -> Optional[Dict[str, Any]]:
        """
        Attempt to parse JSON robustly from a model response.
        Tries multiple fallback strategies to extract JSON objects.
        """
        if not text:
            return None

        text = text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Fallback 1: extract text between braces
        if "{" in text and "}" in text:
            candidate = text[text.find("{"): text.rfind("}") + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass

        # Fallback 2: manually fix common JSON issues
        cleaned = text.replace("'", '"').replace("\n", " ")
        try:
            return json.loads(cleaned)
        except Exception:
            logging.warning("[BaseAgent] Could not extract valid JSON from model response.")
            return None

    # ======================================================
    # Normalization Utilities
    # ======================================================
    @staticmethod
    def normalize_string(value: Optional[str]) -> str:
        if not value:
            return ""
        return " ".join(value.strip().split())

    @staticmethod
    def normalize_list(values: Optional[List[Any]]) -> List[Any]:
        if not values:
            return []
        if isinstance(values, str):
            return [values.strip()]
        return [v for v in values if v is not None and str(v).strip()]

    @staticmethod
    def normalize_dict(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not data:
            return {}
        return {str(k).strip(): v for k, v in data.items() if k is not None}

    # ======================================================
    # Logging & Caching Utilities
    # ======================================================
    def log_cost(self, response: LLMResponse):
        logging.info(
            f"[LLM] Tokens: {response.tokens_used}, Cost: ${response.cost_estimate_usd:.6f}"
        )

    def cached_prompt_path(self) -> Path:
        """Optional: path for storing system prompts for inspection."""
        base = Path("cache/prompts")
        base.mkdir(parents=True, exist_ok=True)
        return base / f"{self.__class__.__name__}.txt"

    def save_system_prompt(self):
        """Save the system prompt to a cache file (optional for debugging)."""
        path = self.cached_prompt_path()
        path.write_text(self.system_prompt, encoding="utf-8")
        logging.info(f"Saved system prompt: {path}")
