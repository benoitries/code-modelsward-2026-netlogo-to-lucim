#!/usr/bin/env python3
"""
Orchestrator V3 Main Entry Point Utility
Main execution function for the V3 ADK orchestrator.
"""

import os
import asyncio
import pathlib
import time
from typing import Dict, Any

from utils.orchestrator.utils_orchestrator_ui import OrchestratorUI
from main_orchestrator import NetLogoOrchestratorPersonaV3ADK
from utils.orchestrator.utils_orchestrator_v3_agent_config import update_agent_configs
from utils.misc.utils_config_constants import DEFAULT_MAX_AUDIT, DEFAULT_AUDIT_MODE, AUDIT_MODE_OPTIONS
from utils.misc.utils_run_reporting import generate_markdown_reports_for_runs


async def main():
    """Main execution function - persona v3 ADK version."""
    try:
        repo_root = pathlib.Path(__file__).resolve().parents[1]
        os.environ.setdefault("INPUT_PERSONA_DIR", str(repo_root / "experimentation" / "input" / "input-persona"))
        os.environ.setdefault("INPUT_NETLOGO_DIR", str(repo_root / "experimentation" / "input" / "input-netlogo"))
        os.environ.setdefault("INPUT_VALID_EXAMPLES_DIR", str(repo_root / "experimentation" / "input" / "input-valid-examples"))
    except Exception:
        pass
    
    ui = OrchestratorUI()
    # Note: API key validation will be done per-model after selection
    # to support different providers (OpenAI, OpenRouter - includes Gemini, Mistral, Llama)
    
    base_names = ui.get_available_base_names()
    if not base_names:
        return
    
    selected_models = ui.select_models()
    if not selected_models:
        return
    
    # Validate API keys for selected models (supports different providers)
    print("\n🔍 Validating API keys for selected models...")
    for model in selected_models:
        if not ui.validate_openai_key(model_name=model):
            print(f"❌ API key validation failed for model: {model}")
            print("   Please ensure the appropriate API key is set in your .env file:")
            from utils.misc.utils_api_key import get_provider_for_model
            provider = get_provider_for_model(model)
            if provider == "gemini":
                print("   GEMINI_API_KEY=your-gemini-api-key")
                print("   (Alternative names: GOOGLE_GEMINI_API_KEY, GENAI_API_KEY, GEMINI_KEY)")
            elif provider == "router":
                print("   OPENROUTER_API_KEY=your-openrouter-api-key")
                print("   (Alternative names: ROUTER_API_KEY, ROUTER_KEY, ROUTER)")
            else:
                print("   OPENAI_API_KEY=your-openai-api-key")
            return
    print("✅ API key validation successful for all selected models")
    
    selected_base_names = ui.select_base_names(base_names)
    if not selected_base_names:
        return
    
    timeout_seconds, timeout_preset = ui.select_timeout_preset()
    reasoning_levels = ui.select_reasoning_effort()
    if not reasoning_levels:
        return
    
    selected_verbosity_levels = ui.select_text_verbosity()
    # Ask for MAX_AUDIT when running orchestrator directly
    max_audit_value = DEFAULT_MAX_AUDIT
    try:
        ma_input = input(f"Max audit iterations (MAX_AUDIT) [Enter for {DEFAULT_MAX_AUDIT}]: ").strip()
        if ma_input:
            ma_val = int(ma_input)
            if ma_val < 0:
                raise ValueError("MAX_AUDIT must be >= 0")
            max_audit_value = ma_val
    except Exception as e:
        print(f"[WARN] Invalid MAX_AUDIT input, using default {DEFAULT_MAX_AUDIT} ({e})")
        max_audit_value = DEFAULT_MAX_AUDIT
    
    # Ask for audit mode (0 = LLM, 1 = classic Python)
    audit_mode_value = DEFAULT_AUDIT_MODE
    try:
        print("\nSelect audit mode:")
        print("  0. LLM auditor verdicts (current behavior)")
        print("  1. Classic Python auditor verdicts (deterministic)")
        am_input = input(f"Choice [Enter for 1 - {DEFAULT_AUDIT_MODE}]: ").strip()
        if am_input:
            if am_input not in {"0", "1"}:
                raise ValueError("Audit mode choice must be 0 or 1")
            audit_mode_value = "llm" if am_input == "0" else "classic"
    except Exception as e:
        print(f"[WARN] Invalid audit mode input, using default {DEFAULT_AUDIT_MODE} ({e})")
        audit_mode_value = DEFAULT_AUDIT_MODE
    all_results = {}
    completed_run_descriptors: list[dict] = []
    total_combinations = (
        len(selected_models) * len(selected_base_names) *
        len(reasoning_levels) * len(selected_verbosity_levels)
    )
    current_combination = 0
    total_execution_start_time = time.time()
    
    for model in selected_models:
        for base_name in selected_base_names:
            for reasoning_config in reasoning_levels:
                orchestrator = NetLogoOrchestratorPersonaV3ADK(model_name=model, audit_mode=audit_mode_value)
                update_agent_configs(
                    orchestrator,
                    reasoning_effort=reasoning_config["effort"],
                    reasoning_summary=reasoning_config["summary"],
                    text_verbosity=None,
                )
                
                for verbosity in selected_verbosity_levels:
                    current_combination += 1
                    ui.print_combination_header(current_combination, total_combinations)
                    update_agent_configs(
                        orchestrator,
                        reasoning_effort=None,
                        reasoning_summary=None,
                        text_verbosity=verbosity,
                    )
                    ui.print_parameter_bundle(
                        model=model, base_name=base_name,
                        reasoning_effort=reasoning_config["effort"],
                        reasoning_summary=reasoning_config["summary"],
                        text_verbosity=verbosity,
                    )
                    
                    results = await orchestrator.run(base_name, max_audit=max_audit_value)
                    
                    reasoning_suffix = f"{reasoning_config['effort']}-{reasoning_config['summary']}"
                    result_key = f"{base_name}_{model}_{reasoning_suffix}_{verbosity}"
                    all_results[result_key] = results
                    
                    run_dir = results.get("run_directory")
                    log_file = results.get("log_file")
                    if run_dir:
                        descriptor = {
                            "run_dir": run_dir,
                            "log_file": log_file,
                        }
                        completed_run_descriptors.append(descriptor)
                        generate_markdown_reports_for_runs([descriptor])
    
    total_execution_time = time.time() - total_execution_start_time
    total_files = len(all_results)
    total_agents = 0
    total_successful_agents = 0
    
    agent_keys = [
        "lucim_operation_model_generator", "lucim_operation_model_auditor", "lucim_scenario_generator", "lucim_scenario_auditor", "lucim_plantuml_diagram_generator", "lucim_plantuml_diagram_auditor",
    ]
    
    for result_key, result in all_results.items():
        if result and isinstance(result.get("results"), dict) and result["results"]:
            inner_results = next(iter(result["results"].values()))
            if isinstance(inner_results, dict):
                for key in agent_keys:
                    if key in inner_results:
                        total_agents += 1
                        agent_result = inner_results.get(key) or {}
                        if isinstance(agent_result, dict) and agent_result.get("data"):
                            total_successful_agents += 1
    
    overall_success_rate = (total_successful_agents / total_agents * 100) if total_agents > 0 else 0
    
    ui.print_final_summary(
        total_execution_time, total_files, total_agents,
        total_successful_agents, overall_success_rate, all_results
    )
    
    if len(completed_run_descriptors) > 1:
        generate_markdown_reports_for_runs(completed_run_descriptors)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[INFO] Orchestrator interrupted by user.")
