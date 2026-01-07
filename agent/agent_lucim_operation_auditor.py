#!/usr/bin/env python3
from typing import Dict, Any
import json
from utils.openai.utils_openai_client import create_and_wait, get_output_text, get_reasoning_summary, format_prompt_for_responses_api, get_openai_client_for_model, build_error_raw_payload, get_usage_tokens
from utils.misc.utils_config_constants import DEFAULT_MODEL, PERSONA_LUCIM_OPERATION_MODEL_AUDITOR, RULES_LUCIM_OPERATION_MODEL, OUTPUT_DIR, get_reasoning_config, AGENT_TIMEOUTS, REVERSE_ENGINEERING_DRIVERS
from utils.misc.utils_response_dump import write_input_instructions_before_api, serialize_response_to_dict
from utils.audit.utils_audit_core import extract_audit_core


def audit_operation_model(
    operation_model_raw_content: str,
    netlogo_lucim_mapping: str,
    netlogo_source_code: str,
    output_dir: str,
    model_name: str
) -> Dict[str, Any]:
    """Audit Operation Model with LLM persona.

    Args:
        operation_model_raw_content: Raw content from output-data.json (may be JSON or other text)
        netlogo_lucim_mapping: NetLogo to LUCIM mapping content (mandatory, matches generator context)
        netlogo_source_code: NetLogo source code (mandatory, matches generator context)
        output_dir: Output directory (mandatory)
        model_name: Model name to use (mandatory)
    
    Note: Python auditor is called separately by orchestrator, not as a fallback.
    """
    try:
        persona_text = PERSONA_LUCIM_OPERATION_MODEL_AUDITOR.read_text(encoding="utf-8")
    except Exception:
        persona_text = ""
    try:
        rules_lucim_operation_model = RULES_LUCIM_OPERATION_MODEL.read_text(encoding="utf-8")
    except Exception:
        rules_lucim_operation_model = ""
    try:
        reverse_engineering_drivers_text = REVERSE_ENGINEERING_DRIVERS.read_text(encoding="utf-8")
    except Exception:
        reverse_engineering_drivers_text = ""

    # Pass raw content to LLM (may be JSON or other text)
    om_content = operation_model_raw_content or ""
    
    # Build instructions matching generator: persona + reverse engineering drivers + mapping + rules
    # Both netlogo_lucim_mapping and rules are mandatory (matching generator structure)
    instructions = f"{persona_text}\n\n{reverse_engineering_drivers_text}\n\n{netlogo_lucim_mapping}\n\n{rules_lucim_operation_model}"
    
    # Build input_text matching generator structure: NETLOGO-SOURCE-CODE + LUCIM-OPERATION-MODEL
    # Both blocks are mandatory (matching generator structure)
    input_text = f"""
<NETLOGO-SOURCE-CODE>
{netlogo_source_code}
</NETLOGO-SOURCE-CODE>

<LUCIM-OPERATION-MODEL>
{om_content}
</LUCIM-OPERATION-MODEL>
"""
    system_prompt = f"{instructions}\n\n{input_text}"
    try:
        # Persist exact prompt before API call
        write_input_instructions_before_api(output_dir, system_prompt)
    except Exception:
        pass

    try:
        # Use provided model (mandatory parameter)
        client = get_openai_client_for_model(model_name)
        # Use get_reasoning_config to get reasoning parameters (same as generator)
        api_config = get_reasoning_config("lucim_operation_model_auditor")
        # Force the run-selected model (overrides DEFAULT_MODEL from configs)
        api_config["model"] = model_name
        api_config.update({
            "instructions": format_prompt_for_responses_api(system_prompt),
            "input": [{"role": "user", "content": system_prompt}]
        })
        timeout = AGENT_TIMEOUTS.get("lucim_operation_model_auditor")
        # Retry at agent level when API returns an empty response considered as a technical error
        max_agent_retries = 2
        attempt = 0
        resp = None
        content = ""
        while attempt <= max_agent_retries:
            resp = create_and_wait(
                client,
                api_config,
                timeout_seconds=timeout,
                stage_name="operation_model_auditor",
            )
            # Serialize raw response for output-raw_response.json
            raw_response_serialized = serialize_response_to_dict(resp)
            content = get_output_text(resp) or ""
            if content.strip():
                break
            attempt += 1
            if attempt > max_agent_retries:
                break
            # Best-effort logger for retries (no dedicated agent logger available here)
            logging.getLogger(__name__).warning(
                "[Retry][agent=operation_model_auditor] Empty response from API, retrying with identical config (attempt %d)",
                attempt + 1,
            )
        # Serialize raw response for output-raw_response.json
        raw_response_serialized = serialize_response_to_dict(resp)
        content = get_output_text(resp) or ""
        # Extract reasoning summary from response (same as Generator)
        # Full reasoning text will be extracted from raw_response in write_all_output_files
        reasoning_summary = get_reasoning_summary(resp)
        # Store raw LLM response text directly (no JSON parsing)
        # extract_audit_core will handle the raw text content
        core = extract_audit_core(content)
        
        # Extract token usage from response (same as PlantUML auditor)
        usage = get_usage_tokens(resp)
        tokens_used = usage.get("total_tokens", 0)
        input_tokens = usage.get("input_tokens", 0)
        api_output_tokens = usage.get("output_tokens", 0)
        reasoning_tokens = usage.get("reasoning_tokens", 0)
        total_output_tokens = api_output_tokens if api_output_tokens is not None else 0
        visible_output_tokens = max((total_output_tokens or 0) - (reasoning_tokens or 0), 0)
        
        # Return raw audit data alongside derived fields, raw_response, and token metrics
        # Full reasoning text will be extracted from raw_response in write_all_output_files
        return {
            "reasoning_summary": reasoning_summary,
            "data": core["data"],
            "verdict": core["verdict"],
            "non-compliant-rules": core["non_compliant_rules"],
            "coverage": core["coverage"],
            "errors": core["errors"],
            "tokens_used": tokens_used,
            "input_tokens": input_tokens,
            "visible_output_tokens": visible_output_tokens,
            "raw_usage": usage,
            "reasoning_tokens": reasoning_tokens,
            "total_output_tokens": total_output_tokens,
            "raw_response": raw_response_serialized
        }
    except Exception as e:
        # No fallback: Python auditor is called separately by orchestrator
        return {
            "reasoning_summary": f"Error during model inference: {e}",
            "verdict": "non-compliant",
            "non-compliant-rules": [{"id": "OP-AUDIT-ERROR", "message": "LLM operation model audit failed"}],
            "coverage": {"total_rules_in_dsl": "0", "evaluated": [], "not_applicable": [], "missing_evaluation": []},
            "data": {},
            "errors": [f"LLM operation model audit error: {e}"],
            "tokens_used": 0,
            "input_tokens": 0,
            "visible_output_tokens": 0,
            "raw_usage": {},
            "reasoning_tokens": 0,
            "total_output_tokens": 0,
            "raw_response": build_error_raw_payload(e)
        }


