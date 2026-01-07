#!/usr/bin/env python3
"""
Configuration file for NetLogo to PlantUML pipeline
Centralizes all file and directory path constants
"""

import os
import pathlib
from pathlib import Path
from typing import Dict, Set

# Import API key utility for automatic .env loading
from utils.misc.utils_api_key import get_api_key_for_model

# Base directory (project root - go up from utils/misc/)
BASE_DIR = pathlib.Path(__file__).resolve().parent.parent.parent

# OpenAI/Gemini/Router API key is selected based on the chosen model (set after DEFAULT_MODEL)

# Input directories
INPUT_NETLOGO_DIR = Path(BASE_DIR / "input-netlogo")
INPUT_VALID_EXAMPLES_DIR = Path(BASE_DIR / "input-valid-examples")
INPUT_PERSONA_DIR = Path(BASE_DIR / "input-persona")

# Output directory
OUTPUT_DIR = BASE_DIR / "output"

# Default persona set
DEFAULT_PERSONA_SET = "persona-v3-limited-agents"

# Persona files (default to DEFAULT_PERSONA_SET)
PERSONA_LUCIM_OPERATION_MODEL_GENERATOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_Operation_Model_Generator.md"
PERSONA_LUCIM_OPERATION_MODEL_AUDITOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_Operation_Model_Auditor.md"
PERSONA_LUCIM_SCENARIO_GENERATOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_Scenario_Generator.md"
PERSONA_LUCIM_SCENARIO_AUDITOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_Scenario_Auditor.md"
PERSONA_LUCIM_PLANTUML_DIAGRAM_GENERATOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_PlantUML_Diagram_Generator.md"
PERSONA_LUCIM_PLANTUML_DIAGRAM_AUDITOR = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "PSN_LUCIM_PlantUML_Diagram_Auditor.md"

# Rules files (default to DEFAULT_PERSONA_SET)
RULES_LUCIM_OPERATION_MODEL = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "RULES_LUCIM_Operation_model.md"
RULES_LUCIM_SCENARIO = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "RULES_LUCIM_Scenario.md"
RULES_LUCIM_PLANTUML_DIAGRAM = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "RULES_LUCIM_PlantUML_Diagram.md"
RULES_MAPPING_NETLOGO_TO_OPERATION_MODEL = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "RULES_MAPPING_NETLOGO_TO_OPERATION_MODEL.md"
REVERSE_ENGINEERING_DRIVERS = INPUT_PERSONA_DIR / DEFAULT_PERSONA_SET / "REVERSE_ENGINEERING_DRIVERS.md"

# File patterns
NETLOGO_CODE_PATTERN = "*-netlogo-code.md"
NETLOGO_INTERFACE_PATTERN = "*-netlogo-interface-*.png"


# Available AI models (single source of truth)
# This is the canonical list of available models for the orchestrator.
# To add or modify models, update this list only.
#
# Model naming conventions:
# - OpenAI models: Use exact model identifier (e.g., "gpt-5-nano-2025-08-07")
# - Gemini models: Use model name (e.g., "gemini-2.5-flash")
# - OpenRouter models: Use full path format "provider/model-name" (e.g., "mistralai/devstral-2512:free")
#
# The orchestrator automatically selects the appropriate API key based on the model name.
# Ensure you have the corresponding API key configured in your .env file.

# MODELSWARD camera-ready list of models
AVAILABLE_MODELS = [
  "gpt-5-nano-2025-08-07",
  "gpt-5-mini-2025-08-07",
  "gpt-5-2025-08-07",
  "gemini-2.5-flash",
  "gemini-2.5-pro",
  "mistralai/devstral-2512:free",
  "qwen/qwen3-235b-a22b-thinking-2507",
  "meta-llama/llama-4-maverick",
]

# Default model derived from AVAILABLE_MODELS
DEFAULT_MODEL = AVAILABLE_MODELS[0]

# API key selected dynamically based on the default model/provider
OPENAI_API_KEY = get_api_key_for_model(DEFAULT_MODEL)


# Default temperature for model generation (SSOT - Single Source of Truth)
# Value: 1.0 (standard default for most LLM APIs)
# Used when temperature is not explicitly set in agent config
# Range: 0.0-2.0 (0.0 = deterministic, 1.0 = balanced, 2.0 = more creative)
DEFAULT_TEMPERATURE = 1

# Default top_p for nucleus sampling (SSOT - Single Source of Truth)
# Value: 1.0 (standard default for most LLM APIs)
# Used when top_p is not explicitly set in agent config
# Range: 0.0-1.0 (0.0 = most conservative, 1.0 = most diverse)
DEFAULT_TOP_P = 1

# Default max audit iterations (SSOT - Single Source of Truth)
# Value: 5 iterations
# Used as the maximum number of audit iterations for each stage (Operation Model, Scenario, PlantUML Diagram)
# Each stage will iterate up to this limit if non-compliant, then proceed to the next stage
DEFAULT_MAX_AUDIT = 5

# Default audit mode (SSOT - Single Source of Truth)
# Value: "classic" (uses deterministic Python auditor verdicts for iteration control)
# Options: "llm" or "classic" (classic uses deterministic Python auditor verdicts)
# The mode is set once at the beginning of a run and applies uniformly to all stages
DEFAULT_AUDIT_MODE = "classic"
AUDIT_MODE_OPTIONS = ["llm", "classic"]

# Models that do not support the temperature parameter (SSOT - Single Source of Truth)
# These models will have temperature excluded from API requests to prevent 400 errors
# Add models to this list as they are discovered to not support temperature
MODELS_WITHOUT_TEMPERATURE = [
    "gpt-5-nano-2025-08-07",
    "gpt-5-mini-2025-08-07",
    "gpt-5-2025-08-07",
]

    

# Agent-specific configurations
# Each agent can be configured with:
# - model: The AI model to use (currently only "gpt-5" supported)
# - reasoning_effort: "minimal", "low", "medium", or "high"
# - reasoning_summary: "auto" or "manual"
# - text_verbosity: "low", "medium", or "high"
AGENT_CONFIGS = {
    "netlogo_abstract_syntax_extractor": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",  # Increased for better parsing accuracy
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "netlogo_interface_image_analyzer": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "behavior_extractor": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",  # Increased for better semantic analysis
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_operation_model_generator": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_operation_model_auditor": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_scenario_generator": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_scenario_auditor": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_plantuml_diagram_generator": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "lucim_plantuml_diagram_auditor": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",  # Default medium for consistency
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    },
    "plantuml_corrector": {
        "model": DEFAULT_MODEL,
        "reasoning_effort": "medium",
        "reasoning_summary": "auto",
        "text_verbosity": "medium"
    }
}

# Timeouts and heartbeat (in seconds)
# Agent-level polling timeouts for OpenAI Responses API
# Default: None (no timeout) for all agents.
# Runs are configured to keep these timeouts disabled so that
# long running calls can complete without being interrupted.
AGENT_TIMEOUTS = {
    "netlogo_abstract_syntax_extractor": None,
    "netlogo_interface_image_analyzer": None,
    "behavior_extractor": None,
    "lucim_operation_model_generator": None,
    "lucim_operation_model_auditor": None,
    "lucim_scenario_generator": None,
    "lucim_scenario_auditor": None,
    "lucim_plantuml_diagram_generator": None,
    "lucim_plantuml_diagram_auditor": None,
    "plantuml_corrector": None,
    "plantuml_final_auditor": None,
}

# Orchestrator watchdog for parallel first stage (syntax plus semantics)
# Default: None (no watchdog).
# Runs always use this no-timeout configuration; there is no CLI override.
ORCHESTRATOR_PARALLEL_TIMEOUT = None
HEARTBEAT_SECONDS = 30  # periodic log while waiting


def ensure_directories():
    """Ensure all required directories exist"""
    for path in (OUTPUT_DIR, INPUT_NETLOGO_DIR, INPUT_PERSONA_DIR):
        try:
            if not path.exists():
                path.mkdir(parents=True, exist_ok=True)
        except FileExistsError:
            # Path may be an existing symlink or file; do not attempt to mkdir
            pass
    # INPUT_VALID_EXAMPLES_DIR is a symlink, don't try to create it


def model_supports_temperature(model_name: str) -> bool:
    """Check if a model supports the temperature parameter.
    
    Args:
        model_name: The model name to check (e.g., "gpt-5-mini-2025-08-07")
    
    Returns:
        True if the model supports temperature, False otherwise
    """
    return model_name not in MODELS_WITHOUT_TEMPERATURE


# OpenRouter reasoning/text support cache (SSOT for agent configs)
# Keys are model names from AVAILABLE_MODELS; values are:
# - None: not yet probed at runtime
# - True: reasoning/text supported (probe succeeded)
# - False: reasoning/text not supported (probe failed or provider rejected params)
OPENROUTER_REASONING_TEXT_SUPPORT: Dict[str, object] = {
    model_name: None for model_name in AVAILABLE_MODELS
}


def get_agent_config(agent_name: str) -> dict:
    """Get the complete configuration for a specific agent"""
    return AGENT_CONFIGS[agent_name]

def get_reasoning_config(agent_name: str) -> dict:
    """Get the complete API configuration for an agent including reasoning, text and model"""
    agent_config = get_agent_config(agent_name)
    model_name = agent_config["model"]

    api_config = {
        "model": model_name
    }

    api_config["reasoning"] = {
        "effort": agent_config["reasoning_effort"],
        "summary": agent_config["reasoning_summary"]
    }

    api_config["text"] = {
        "verbosity": agent_config.get("text_verbosity", "medium")
    }

    # Only add temperature if the model supports it
    if model_supports_temperature(model_name):
        api_config["temperature"] = agent_config.get("temperature", DEFAULT_TEMPERATURE)
    api_config["top_p"] = agent_config.get("top_p", DEFAULT_TOP_P)

    return api_config



 

# Unified Agent Response Schema (common fields only; agent-specific structures live in persona/DSL files)
AGENT_RESPONSE_SCHEMA = {
    "common_fields": {
        "agent_type": str,
        "model": str,
        "timestamp": str,
        "base_name": str,
        # Accept integer or string step numbers, and allow None during early wiring
        "step_number": (int, str, type(None)),
        "reasoning_summary": str,
        # Standardized structure: errors is None on success, list on failure
        "errors": (list, type(None)),
        # Allow data to be dict, list, string (raw LLM response), or None when upstream returns empty content
        "data": (dict, list, str, type(None))
    }
}

def validate_agent_response(agent_type: str, response: dict) -> list:
    """Validate that response contains required common fields with correct types.

    Agent-specific data structure requirements are defined in input-persona files and are
    not duplicated here to avoid drift. Downstream agents should validate content based on
    those authoritative references when needed.
    
    Note: The 'data' field can now be a string (raw LLM response), dict, list, or None.
    """
    errors = []

    for field, field_type in AGENT_RESPONSE_SCHEMA["common_fields"].items():
        if field not in response:
            errors.append(f"Missing required field: {field}")
        # Special case: agent 2a (netlogo_interface_image_analyzer) returns data as array
        elif field == "data" and agent_type == "netlogo_interface_image_analyzer":
            if not isinstance(response[field], (list, dict, type(None))):
                errors.append(f"Field {field} must be of type (list, dict, NoneType) for {agent_type}")
        # All generator agents now store raw LLM response text (string) in data field
        # Accept string, dict, list, or None for data field
        elif field == "data":
            if not isinstance(response[field], (str, dict, list, type(None))):
                errors.append(f"Field {field} must be of type (str, list, dict, NoneType) for {agent_type}")
        # If schema permits multiple types, isinstance handles tuple typing
        elif not isinstance(response[field], field_type):
            errors.append(f"Field {field} must be of type {field_type}")

    return errors


# Response Schema Constants (moved from response_schema_expected.py)
# Expected top-level key sets for each agent's response.json.
# These sets enforce exact presence: not less, not more.

COMMON_KEYS = {
    "agent_type",
    "model",
    "timestamp",
    "base_name",
    "step_number",
    "reasoning_summary",
    "data",
    "errors",
    "tokens_used",
    "input_tokens",
    "visible_output_tokens",
    "reasoning_tokens",
    "total_output_tokens",
    # Include raw_usage as existing agents store it in reasoning payload, not in response.json
}

# raw_response is part of the complete response
OPTIONAL_KEYS = {"raw_response"}

AGENT_KEYS: Dict[str, Set[str]] = {
    "lucim_operation_model_generator": COMMON_KEYS | OPTIONAL_KEYS,
    "lucim_operation_model_auditor": COMMON_KEYS | OPTIONAL_KEYS,
    "lucim_scenario_generator": COMMON_KEYS | OPTIONAL_KEYS,
    "lucim_scenario_auditor": COMMON_KEYS | OPTIONAL_KEYS,
    "lucim_plantuml_diagram_generator": COMMON_KEYS | OPTIONAL_KEYS,
    "lucim_plantuml_diagram_auditor": COMMON_KEYS | OPTIONAL_KEYS,
}


def expected_keys_for_agent(agent_type: str) -> Set[str]:
    """Get expected keys for a specific agent type."""
    return AGENT_KEYS[agent_type]


def get_persona_file_paths(persona_set: str = DEFAULT_PERSONA_SET) -> Dict[str, Path]:
    """
    Get persona file paths for a specific persona set.
    
    Args:
        persona_set: Name of the persona set (subfolder in input-persona)
        
    Returns:
        Dictionary mapping persona file names to their paths
    """
    persona_dir = INPUT_PERSONA_DIR / persona_set
    
    return {
        "lucim_operation_model_generator": persona_dir / "PSN_LUCIM_Operation_Model_Generator.md",
        "lucim_operation_model_auditor": persona_dir / "PSN_LUCIM_Operation_Model_Auditor.md",
        "lucim_scenario_generator": persona_dir / "PSN_LUCIM_Scenario_Generator.md",
        "lucim_plantuml_diagram_generator": persona_dir / "PSN_LUCIM_PlantUML_Diagram_Generator.md",
        "lucim_plantuml_diagram_auditor": persona_dir / "PSN_LUCIM_PlantUML_Diagram_Auditor.md",
        "netlogo_lucim_mapping": persona_dir / "RULES_MAPPING_NETLOGO_TO_OPERATION_MODEL.md",
    }


def get_persona_file_path(persona_set: str, file_type: str) -> Path:
    """
    Get a specific persona file path for a persona set.
    
    Args:
        persona_set: Name of the persona set
        file_type: Type of persona file (e.g., 'syntax_parser', 'lucim_rules')
        
    Returns:
        Path to the requested persona file
    """
    persona_paths = get_persona_file_paths(persona_set)
    return persona_paths[file_type]
