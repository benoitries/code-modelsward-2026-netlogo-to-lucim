#!/usr/bin/env python3
"""
NetLogo LUCIM Operation Model Generator Agent using OpenAI models
Generates / Corrects LUCIM operation model from NetLogo source using OpenAI models.
"""

import os
import json
import datetime
import pathlib
import tiktoken
from typing import Dict, Any
from google.adk.agents import LlmAgent
from openai import OpenAI
from utils.misc.utils_response_dump import serialize_response_to_dict, write_input_instructions_before_api, write_all_output_files

from utils.misc.utils_config_constants import (
    PERSONA_LUCIM_OPERATION_MODEL_GENERATOR, OUTPUT_DIR,
    get_reasoning_config, DEFAULT_MODEL, RULES_LUCIM_OPERATION_MODEL, REVERSE_ENGINEERING_DRIVERS)
from utils.misc.utils_path import sanitize_agent_name




class LucimOperationModelGeneratorAgent(LlmAgent):
    model: str = DEFAULT_MODEL
    timestamp: str = ""
    name: str = "NetLogo LUCIM Operation Model Generator"

    client: OpenAI = None
    reasoning_effort: str = "medium"
    reasoning_summary: str = "auto"
    text_verbosity: str = "medium"
    persona_path: str = ""
    persona_text: str = ""
    lucim_rules_path: str = ""
    rules_lucim_operation_model: str = ""
    reverse_engineering_drivers_path: str = ""
    reverse_engineering_drivers_text: str = ""

    def __init__(self, model_name: str = DEFAULT_MODEL, external_timestamp: str = None):
        super().__init__(
            name=f"netlogo_lucim_operation_model_generator_agent_{sanitize_agent_name(model_name)}",
            description="LUCIM Operation Model Generator agent for NetLogo models"
        )
        self.model = model_name
        self.timestamp = external_timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M")
        # Configure OpenAI client with automatic provider detection based on model
        from utils.openai.utils_openai_client import get_openai_client_for_model
        self.client = get_openai_client_for_model(self.model)
        try:
            self.persona_path = str(PERSONA_LUCIM_OPERATION_MODEL_GENERATOR)
            self.persona_text = pathlib.Path(self.persona_path).read_text(encoding="utf-8")
        except Exception:
            self.persona_text = ""
        try:
            self.lucim_rules_path = str(RULES_LUCIM_OPERATION_MODEL)
            self.rules_lucim_operation_model = pathlib.Path(self.lucim_rules_path).read_text(encoding="utf-8")
        except Exception:
            self.rules_lucim_operation_model = ""
        try:
            self.reverse_engineering_drivers_path = str(REVERSE_ENGINEERING_DRIVERS)
            self.reverse_engineering_drivers_text = pathlib.Path(self.reverse_engineering_drivers_path).read_text(encoding="utf-8")
        except Exception:
            self.reverse_engineering_drivers_text = ""

    def update_reasoning_config(self, reasoning_effort: str, reasoning_summary: str):
        self.reasoning_effort = reasoning_effort
        self.reasoning_summary = reasoning_summary

    def update_text_config(self, text_verbosity: str):
        self.text_verbosity = text_verbosity

    def update_persona_path(self, persona_path: str) -> None:
        if not persona_path:
            return
        self.persona_path = persona_path
        try:
            self.persona_text = pathlib.Path(persona_path).read_text(encoding="utf-8")
        except Exception:
            self.persona_text = ""

    def update_lucim_rules_path(self, rules_path: str) -> None:
        if not rules_path:
            return
        self.lucim_rules_path = rules_path
        try:
            self.rules_lucim_operation_model = pathlib.Path(rules_path).read_text(encoding="utf-8")
        except Exception:
            self.rules_lucim_operation_model = ""

    def update_reverse_engineering_drivers_path(self, drivers_path: str) -> None:
        if not drivers_path:
            return
        self.reverse_engineering_drivers_path = drivers_path
        try:
            self.reverse_engineering_drivers_text = pathlib.Path(drivers_path).read_text(encoding="utf-8")
        except Exception:
            self.reverse_engineering_drivers_text = ""

    def count_input_tokens(self, instructions: str, input_text: str) -> int:
        try:
            try:
                encoding = tiktoken.encoding_for_model(self.model)
            except Exception:
                encoding = tiktoken.get_encoding("cl100k_base")
            full_input = f"{instructions}\n\n{input_text}"
            token_count = len(encoding.encode(full_input))
            return token_count
        except Exception:
            full_input = f"{instructions}\n\n{input_text}"
            estimated_tokens = len(full_input) // 4
            return estimated_tokens

    def generate_lucim_operation_model(
        self,
        netlogo_source_code: str,
        netlogo_lucim_mapping: str,
        auditor_feedback: Dict[str, Any],
        previous_operation_model: Dict[str, Any] | None,
        output_dir: str = None,
    ) -> Dict[str, Any]:
        """
        Generate / Correct LUCIM operation model
        """
        # Lazy-import heavy client utilities with retry to avoid transient FS timeouts
        def _import_utils_openai_client():
            import time as _time
            last_err = None
            for _ in range(3):
                try:
                    from utils.openai.utils_openai_client import (
                        create_and_wait as _create_and_wait,
                        get_output_text as _get_output_text,
                        get_reasoning_summary as _get_reasoning_summary,
                        get_usage_tokens as _get_usage_tokens,
                        format_prompt_for_responses_api as _format_prompt_for_responses_api,
                    )
                    return _create_and_wait, _get_output_text, _get_reasoning_summary, _get_usage_tokens, _format_prompt_for_responses_api
                except TimeoutError as e:  # Errno 60 on network FS
                    last_err = e
                    _time.sleep(0.5)
                except Exception as e:
                    last_err = e
                    break
            raise last_err if last_err else RuntimeError("Failed to import utils_openai_client")

        create_and_wait, get_output_text, get_reasoning_summary, get_usage_tokens, format_prompt_for_responses_api = _import_utils_openai_client()

        instructions = (
            f"{self.persona_text}\n\n"
            f"{self.reverse_engineering_drivers_text}\n\n"
            f"{netlogo_lucim_mapping}\n\n"
            f"{self.rules_lucim_operation_model}\n\n"
        )
        input_text = f"""

<NETLOGO-SOURCE-CODE>
{netlogo_source_code}
</NETLOGO-SOURCE-CODE>

"""
        # Always include auditor report and previous model blocks (empty on first call)
        # Use raw text copy without json.dumps or markdown fences
        try:
            if auditor_feedback:
                if isinstance(auditor_feedback, str):
                    auditor_text = auditor_feedback
                else:
                    auditor_text = str(auditor_feedback)
            else:
                auditor_text = ""
        except Exception:
            auditor_text = ""
        input_text += f"\n<AUDIT-REPORT>\n{auditor_text}\n</AUDIT-REPORT>\n"

        try:
            if previous_operation_model is not None:
                if isinstance(previous_operation_model, str):
                    prev_model_text = previous_operation_model
                else:
                    prev_model_text = str(previous_operation_model)
            else:
                prev_model_text = ""
        except Exception:
            prev_model_text = ""
        input_text += f"\n<PREVIOUS-LUCIM-OPERATION-MODEL>\n{prev_model_text}\n</PREVIOUS-LUCIM-OPERATION-MODEL>\n"
        system_prompt = f"{instructions}\n\n{input_text}"
        base_output_dir = output_dir if output_dir is not None else OUTPUT_DIR
        write_input_instructions_before_api(base_output_dir, system_prompt)

        exact_input_tokens = self.count_input_tokens(instructions, input_text)
        try:
            api_config = get_reasoning_config("lucim_operation_model_generator")
            # Force the run-selected model (overrides DEFAULT_MODEL from configs)
            api_config["model"] = self.model
            if "reasoning" in api_config:
                api_config["reasoning"]["effort"] = self.reasoning_effort
                api_config["reasoning"]["summary"] = self.reasoning_summary
            if "text" in api_config:
                api_config["text"]["verbosity"] = self.text_verbosity
            api_config.update({
                "instructions": format_prompt_for_responses_api(system_prompt),
                "input": [{"role": "user", "content": system_prompt}]
            })
            
            # Log effective reasoning/text options (proof they are set before API call)
            import logging
            agent_logger = logging.getLogger(f"agent_{self.model}_{self.timestamp}")
            agent_logger.info("=" * 80)
            agent_logger.info("AGENT API CONFIG - EFFECTIVE PARAMETERS (PROOF):")
            agent_logger.info(f"  Model: {api_config.get('model', 'N/A')}")
            if "reasoning" in api_config:
                reasoning = api_config["reasoning"]
                agent_logger.info(f"  [PROOF] Reasoning effort: {reasoning.get('effort', 'N/A')}")
                agent_logger.info(f"  [PROOF] Reasoning summary: {reasoning.get('summary', 'N/A')}")
            else:
                agent_logger.info(f"  [PROOF] Reasoning: N/A (not in api_config)")
            if "text" in api_config:
                text = api_config["text"]
                agent_logger.info(f"  [PROOF] Text verbosity: {text.get('verbosity', 'N/A')}")
            else:
                agent_logger.info(f"  [PROOF] Text verbosity: N/A (not in api_config)")
            agent_logger.info("=" * 80)
            
            from utils.misc.utils_config_constants import AGENT_TIMEOUTS
            timeout = AGENT_TIMEOUTS.get("lucim_operation_model_generator")
            # Retry at agent level when API returns an empty response considered as a technical error
            max_agent_retries = 2
            attempt = 0
            content = ""
            reasoning_summary = ""
            raw_response_serialized = {}
            response = None
            while attempt <= max_agent_retries:
                response = create_and_wait(
                    self.client,
                    api_config,
                    timeout_seconds=timeout,
                    stage_name="operation_model_generator",
                )
                content = get_output_text(response)
                reasoning_summary = get_reasoning_summary(response)
                raw_response_serialized = serialize_response_to_dict(response)
                if content and content.strip():
                    break
                # Log and retry on empty content, keeping identical prompt and parameters
                attempt += 1
                if attempt > max_agent_retries:
                    break
                agent_logger.warning(
                    "[Retry][agent=operation_model_generator] Empty response from API, retrying with identical config (attempt %d)",
                    attempt + 1,
                )

            if not content or content.strip() == "":
                # Extract token usage even for empty responses
                usage = get_usage_tokens(response, exact_input_tokens=exact_input_tokens)
                tokens_used = usage.get("total_tokens", 0)
                input_tokens = usage.get("input_tokens", 0)
                output_tokens = usage.get("output_tokens", 0)
                reasoning_tokens = usage.get("reasoning_tokens", 0)
                visible_output_tokens = max((output_tokens or 0) - (reasoning_tokens or 0), 0)
                total_output_tokens = visible_output_tokens + (reasoning_tokens or 0)
                return {
                    "reasoning_summary": "Received empty response from API after retries",
                    "data": None,
                    "errors": ["Empty response from API - this may indicate a model issue or timeout"],
                    "tokens_used": tokens_used,
                    "input_tokens": input_tokens,
                    "visible_output_tokens": visible_output_tokens,
                    "total_output_tokens": total_output_tokens,
                    "reasoning_tokens": reasoning_tokens,
                    "raw_usage": usage,
                    "raw_response": raw_response_serialized
                }
            # Store raw text content directly (no JSON parsing)
            # The raw text will be written to output-data.json and passed to the auditor
            operation_model_raw_text = content
            usage = get_usage_tokens(response, exact_input_tokens=exact_input_tokens)
            tokens_used = usage.get("total_tokens", 0)
            input_tokens = usage.get("input_tokens", 0)
            output_tokens = usage.get("output_tokens", 0)
            reasoning_tokens = usage.get("reasoning_tokens", 0)
            visible_output_tokens = max((output_tokens or 0) - (reasoning_tokens or 0), 0)
            total_output_tokens = visible_output_tokens + (reasoning_tokens or 0)
            return {
                "reasoning_summary": reasoning_summary,
                "data": operation_model_raw_text,  # Store raw text content (no JSON parsing)
                "errors": None,
                "tokens_used": tokens_used,
                "input_tokens": input_tokens,
                "visible_output_tokens": visible_output_tokens,
                "raw_usage": usage,
                "reasoning_tokens": reasoning_tokens,
                "total_output_tokens": total_output_tokens,
                "raw_response": raw_response_serialized
            }
        except Exception as e:
            from utils.openai.utils_openai_client import build_error_raw_payload
            return {
                "reasoning_summary": f"Error during model inference after retries: {e}",
                "data": None,
                "errors": [f"Model inference error: {e}", f"Model used: {self.model}"],
                "tokens_used": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "visible_output_tokens": 0,
                "total_output_tokens": 0,
                "reasoning_tokens": 0,
                "raw_usage": {},
                "raw_response": build_error_raw_payload(e)
            }

    def save_results(self, results: Dict[str, Any], base_name: str, model_name: str, step_number = None, output_dir = None):
        if output_dir is None:
            output_dir = OUTPUT_DIR
        write_all_output_files(
            output_dir=output_dir,
            results=results,
            agent_type="lucim_operation_model_generator",
            base_name=base_name,
            model=self.model,
            timestamp=self.timestamp,
            reasoning_effort=self.reasoning_effort,
            step_number=step_number
        )



