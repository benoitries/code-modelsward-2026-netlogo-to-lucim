#!/usr/bin/env python3
"""
LUCIM PlantUML Diagram Generator Agent using OpenAI models
Generates PlantUML sequence diagrams from scenario JSON files using OpenAI models.
"""

import os
import json
import datetime
import pathlib
import tiktoken
from typing import Dict, Any, Optional
from utils.misc.utils_config_constants import (
    PERSONA_LUCIM_PLANTUML_DIAGRAM_GENERATOR, OUTPUT_DIR,
    get_reasoning_config, DEFAULT_MODEL, RULES_LUCIM_PLANTUML_DIAGRAM)
from utils.misc.utils_path import sanitize_agent_name

from google.adk.agents import LlmAgent
from openai import OpenAI
from utils.openai.utils_openai_client import create_and_wait, get_output_text, get_reasoning_summary, get_usage_tokens, format_prompt_for_responses_api
from utils.misc.utils_response_dump import serialize_response_to_dict, write_all_output_files, write_input_instructions_before_api
from utils.misc.utils_schema_loader import get_template_for_agent, validate_data_against_template

# Configuration
PERSONA_FILE = PERSONA_LUCIM_PLANTUML_DIAGRAM_GENERATOR

WRITE_FILES = True



class LUCIMPlantUMLDiagramGeneratorAgent(LlmAgent):
    model: str = DEFAULT_MODEL
    timestamp: str = ""
    name: str = "NetLogo PlantUML Writer"
    
    client: OpenAI = None
    reasoning_effort: str = "medium"
    reasoning_summary: str = "auto"  # Add client field
    text_verbosity: str = "medium"
    persona_path: str = ""
    persona_text: str = ""
    
    
    def __init__(self, model_name: str = DEFAULT_MODEL, external_timestamp: str = None):
        super().__init__(
            name=f"netlogo_lucim_plantuml_diagram_generator_agent_{sanitize_agent_name(model_name)}",
            description="LUCIM PlantUML generator agent for generating sequence diagrams from scenarios"
        )
        self.model = model_name
        
        # Use external timestamp if provided, otherwise generate new one
        if external_timestamp:
            self.timestamp = external_timestamp
        else:
            # Format: YYYYMMDD_HHMM for better readability
            self.timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
        
        # Configure OpenAI client with automatic provider detection based on model
        from utils.openai.utils_openai_client import get_openai_client_for_model
        self.client = get_openai_client_for_model(self.model)
        # Initialize persona and rules from defaults; orchestrator can override
        try:
            self.persona_path = str(PERSONA_FILE)
            self.persona_text = pathlib.Path(self.persona_path).read_text(encoding="utf-8")
        except Exception:
            self.persona_text = ""
        
    
    def update_reasoning_config(self, reasoning_effort: str, reasoning_summary: str):
        """
        Update reasoning configuration for this agent.
        
        Args:
            reasoning_effort: "low", "medium", or "high"
            reasoning_summary: "auto" or "manual"
        """
        self.reasoning_effort = reasoning_effort
        self.reasoning_summary = reasoning_summary
    
    def update_text_config(self, text_verbosity: str):
        """Update text verbosity configuration for this agent."""
        self.text_verbosity = text_verbosity
    
    def apply_config(self, config: Dict[str, Any]) -> None:
        """Apply a unified configuration bundle to this agent.

        Supported keys (optional): "reasoning_effort", "reasoning_summary", "text_verbosity".
        Unknown keys are ignored.
        """
        if not isinstance(config, dict):
            return
        for key in ("reasoning_effort", "reasoning_summary", "text_verbosity"):
            value = config.get(key)
            if value is not None:
                setattr(self, key, value)
    
    def update_persona_path(self, persona_path: str) -> None:
        if not persona_path:
            return
        self.persona_path = persona_path
        try:
            self.persona_text = pathlib.Path(persona_path).read_text(encoding="utf-8")
        except Exception as e:
            print(f"[WARNING] Failed to load persona file: {persona_path} ({e})")
            self.persona_text = ""
    
    def count_input_tokens(self, instructions: str, input_text: str) -> int:
        """
        Count input tokens exactly using tiktoken for the given model.
        
        Args:
            instructions: The persona/instructions text
            input_text: The actual input text (filename + code)
            
        Returns:
            Exact token count for the input
        """
        try:
            # Get the appropriate encoding for the model
            try:
                encoding = tiktoken.encoding_for_model(self.model)
            except Exception:
                encoding = tiktoken.get_encoding("cl100k_base")
            
            # Combine instructions and input text (this is what gets sent to the model)
            full_input = f"{instructions}\n\n{input_text}"
            
            # Count tokens
            token_count = len(encoding.encode(full_input))
            return token_count
            
        except Exception as e:
            print(f"[WARNING] Failed to count input tokens with tiktoken: {e}")
            # Fallback to character-based estimation
            full_input = f"{instructions}\n\n{input_text}"
            estimated_tokens = len(full_input) // 4  # Rough estimate: 4 chars per token
            return estimated_tokens
        
    def generate_plantuml_diagrams(self, lucim_scenario: Dict[str, Any], audit_report: Any, previous_diagram: Dict[str, Any] | str | None = None, output_dir: Optional[pathlib.Path] = None) -> Dict[str, Any]:
        """
        Generate PlantUML sequence diagrams from scenario JSON data using the PlantUML Writer persona.
        
        Args:
            lucim_scenario (Dict[str, Any]): Scenario JSON data containing one typical scenario.
            audit_report (Any): Full compliance report from the previous audit (dict preferred; list of non-compliant rules also accepted).
            output_dir (Optional[pathlib.Path], optional): Optional output directory for file outputs. Defaults to None.
        
        Returns:
            Dict[str, Any]: Dictionary containing reasoning, PlantUML diagrams, and any errors.
        """
        # Resolve base output directory (use provided output_dir or fall back to OUTPUT_DIR)
        base_output_dir = output_dir if output_dir is not None else OUTPUT_DIR
        
        # Ensure persona is present
        if not self.persona_text or self.persona_text.strip() == "":
            return {
                "reasoning_summary": "Missing mandatory input: Persona for PlantUML Diagram Generator",
                "data": None,
                "errors": ["Persona PSN_LUCIM_PlantUML_Diagram_Generator.md is required but not provided"],
                "tokens_used": 0,
                "input_tokens": 0,
                "output_tokens": 0
            }

        # Build canonical instructions: persona + PlantUML Diagram rules
        try:
            diagram_rules_text = RULES_LUCIM_PLANTUML_DIAGRAM.read_text(encoding="utf-8")
        except Exception:
            diagram_rules_text = ""
        instructions = f"{self.persona_text}\n\n{diagram_rules_text}".strip()

        # Normalize input to handle list of scenarios or single scenario.
        # Expected final block to send to the model: { "scenario": { ... } }
        normalized_input = lucim_scenario
        # Unwrap top-level {"data": ...}
        if isinstance(normalized_input, dict) and "data" in normalized_input:
            normalized_input = normalized_input["data"]
        # If list, take the first item (typical scenario)
        first_item = None
        if isinstance(normalized_input, list) and len(normalized_input) > 0:
            first_item = normalized_input[0]
        elif isinstance(normalized_input, dict):
            first_item = normalized_input
        # Derive scenario block
        scenario_block = None
        if isinstance(first_item, dict):
            if isinstance(first_item.get("scenario"), dict):
                scenario_block = first_item.get("scenario")
            elif all(k in first_item for k in ("name", "description", "messages")):
                scenario_block = first_item
        # Build input text with required tagged sections
        # Use raw text copy without json.dumps or markdown fences
        scenario_data = {"scenario": scenario_block} if scenario_block is not None else normalized_input
        if isinstance(scenario_data, str):
            scenario_text = scenario_data
        else:
            scenario_text = str(scenario_data)
        input_text = f"""
<LUCIM-SCENARIO>
{scenario_text}
</LUCIM-SCENARIO>
"""

        # Optional: guided rewrite via audit report
        # Prefer embedding full report when a dict is provided; otherwise accept legacy list of non-compliant rules
        if isinstance(audit_report, dict):
            try:
                audit_text = str(audit_report)
                input_text += f"\n<AUDIT-REPORT>\n{audit_text}\n</AUDIT-REPORT>\n"
            except Exception:
                pass
        elif isinstance(audit_report, list):
            try:
                audit_text = str(audit_report)
                input_text += f"\n<NON-COMPLIANT-RULES>\n{audit_text}\n</NON-COMPLIANT-RULES>\n"
            except Exception:
                pass
        # Optional: previous diagram to support iterative corrections
        if previous_diagram is not None:
            try:
                if isinstance(previous_diagram, str):
                    input_text += f"\n<PLANTUML-DIAGRAM-PREVIOUS>\n{previous_diagram}\n</PLANTUML-DIAGRAM-PREVIOUS>\n"
                else:
                    prev_diagram_text = str(previous_diagram)
                    input_text += f"\n<PREVIOUS-DIAGRAM-DATA>\n{prev_diagram_text}\n</PREVIOUS-DIAGRAM-DATA>\n"
            except Exception:
                pass

        # Create single system_prompt variable for both API call and file generation
        system_prompt = f"{instructions}\n\n{input_text}"
        
        # Write input-instructions.md BEFORE API call for debugging
        write_input_instructions_before_api(base_output_dir, system_prompt)
        
        # Count input tokens exactly
        exact_input_tokens = self.count_input_tokens(instructions, input_text)
        
        try:
            # Create response using OpenAI Responses API
            api_config = get_reasoning_config("lucim_plantuml_diagram_generator")
            # Force the run-selected model (overrides DEFAULT_MODEL from configs)
            api_config["model"] = self.model
            # Update reasoning configuration with agent's settings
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
            timeout = AGENT_TIMEOUTS.get("lucim_plantuml_diagram_generator")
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
                    stage_name="plantuml_generator",
                )
                # Extract content and reasoning via helpers
                content = get_output_text(response)
                reasoning_summary = get_reasoning_summary(response)
                raw_response_serialized = serialize_response_to_dict(response)
                if content and content.strip():
                    break
                attempt += 1
                if attempt > max_agent_retries:
                    break
                agent_logger.warning(
                    "[Retry][agent=plantuml_generator] Empty response from API, retrying with identical config (attempt %d)",
                    attempt + 1,
                )
            
            # Check if response is empty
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
            
            # Parse JSON response and extract data or errors following the new format
            # Expected format: {"data": {"plantuml-diagram": "..."}, "errors": null}
            # Or error format: {"data": null, "errors": ["error1", "error2"]}
            parsed_data = None
            extracted_data = None
            extracted_errors = None
            
            try:
                from utils.openai.utils_openai_client import parse_json_response
                parsed_data = parse_json_response(content)
            except (ValueError, json.JSONDecodeError) as e:
                # If JSON parsing fails, try to extract PlantUML directly from text
                if "@startuml" in content and "@enduml" in content:
                    # Found PlantUML in raw text, wrap it in the new format
                    extracted_data = {
                        "plantuml-diagram": content
                    }
                else:
                    # No valid JSON and no PlantUML found, treat as error
                    extracted_errors = [f"Failed to parse JSON response: {e}", "Response content may be malformed"]
            
            # Extract data or errors from parsed JSON
            if parsed_data is not None:
                if isinstance(parsed_data, dict):
                    # Check for new format: {"data": {"plantuml-diagram": "..."}, "errors": null}
                    if "data" in parsed_data and parsed_data.get("data") is not None:
                        data_node = parsed_data.get("data")
                        if isinstance(data_node, dict):
                            # Extract plantuml-diagram from data node
                            if "plantuml-diagram" in data_node:
                                extracted_data = {"plantuml-diagram": data_node["plantuml-diagram"]}
                            # Fallback: check for legacy format with nested diagram
                            elif "diagram" in data_node and isinstance(data_node["diagram"], dict):
                                diagram_node = data_node["diagram"]
                                if "plantuml" in diagram_node:
                                    extracted_data = {"plantuml-diagram": diagram_node["plantuml"]}
                            # Fallback: check if data_node itself is a string (legacy format)
                            elif isinstance(data_node, str) and "@startuml" in data_node:
                                extracted_data = {"plantuml-diagram": data_node}
                    
                    # Check for errors if data is null or not found
                    if extracted_data is None:
                        if "errors" in parsed_data:
                            errors_value = parsed_data.get("errors")
                            if errors_value is not None:
                                if isinstance(errors_value, list):
                                    extracted_errors = errors_value
                                else:
                                    extracted_errors = [str(errors_value)]
                            else:
                                # data is null and errors is null - treat as error
                                extracted_errors = ["Response contains null data and null errors"]
                        else:
                            # No data and no errors field - treat as error
                            extracted_errors = ["Response does not contain 'data' or 'errors' field"]
            
            # Extract token usage from response (centralized helper)
            usage = get_usage_tokens(response, exact_input_tokens=exact_input_tokens)
            tokens_used = usage.get("total_tokens", 0)
            input_tokens = usage.get("input_tokens", 0)
            api_output_tokens = usage.get("output_tokens", 0)
            reasoning_tokens = usage.get("reasoning_tokens", 0)
            total_output_tokens = api_output_tokens if api_output_tokens is not None else max((tokens_used or 0) - (input_tokens or 0), 0)
            visible_output_tokens = max((total_output_tokens or 0) - (reasoning_tokens or 0), 0)
            usage_dict = usage

            # Return standardized format: data contains the extracted structure, errors is None or list
            return {
                "reasoning_summary": reasoning_summary,
                "data": extracted_data,  # Dict with "plantuml-diagram" key, or None
                "errors": extracted_errors,  # List of errors, or None
                "tokens_used": tokens_used,
                "input_tokens": input_tokens,
                "visible_output_tokens": visible_output_tokens,
                "raw_usage": usage_dict,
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
        """Save parsing results using unified output file generation."""
        if not WRITE_FILES:
            return
            
        # Resolve base output directory (per-agent if provided)
        base_output_dir = output_dir if output_dir is not None else OUTPUT_DIR
        
        # Optional: Validate data against persona template (shallow)
        try:
            template = get_template_for_agent("lucim_plantuml_diagram_generator")
            if template is not None:
                report = validate_data_against_template(results.get("data"), template)
                if report.get("missing_keys"):
                    print(f"[WARNING] Data is missing keys from persona template: {report['missing_keys']}")
        except Exception as e:
            print(f"[WARNING] Persona template validation failed (lucim_plantuml_diagram_generator): {e}")

        # Extract PlantUML diagram text for special file handling
        # Handle new format: results["data"] is a dict with "plantuml-diagram" key, or None
        data_value = results.get("data")
        diagram_text = self._extract_plantuml_text(data_value) if data_value else None

        # Ensure results["data"] is in the correct format for write_all_output_files
        # Format should be: {"plantuml-diagram": "..."} or None
        if data_value is not None and isinstance(data_value, dict):
            # Already in correct format (dict with "plantuml-diagram" key)
            if "plantuml-diagram" not in data_value:
                # Convert legacy format to new format if needed
                diagram_text_from_data = self._extract_plantuml_text(data_value)
                if diagram_text_from_data:
                    results["data"] = {"plantuml-diagram": diagram_text_from_data}
                    diagram_text = diagram_text_from_data
        elif data_value is None:
            # No data, check if we have errors
            if results.get("errors") is None:
                # Neither data nor errors - try to extract from raw_response as fallback
                diagram_text = None

        # Defensive fallback: if no data detected, attempt to extract UML directly from raw_response text
        if (not diagram_text or "@startuml" not in diagram_text or "@enduml" not in diagram_text):
            try:
                raw = results.get("raw_response")
                # Attempt to find a text field containing the UML block
                uml_text = ""
                import re
                raw_json = json.dumps(raw) if not isinstance(raw, (dict, list)) else json.dumps(raw)
                m = re.search(r"@startuml[\s\S]*?@enduml", raw_json)
                if m:
                    # Unescape common JSON escapes (minimal)
                    uml_text = m.group(0)
                    uml_text = uml_text.replace("\\n", "\n").replace("\\t", "\t").replace("\\\"", '"')
                if uml_text and "@startuml" in uml_text and "@enduml" in uml_text:
                    diagram_text = uml_text
                    # Backfill data structure in new format
                    results["data"] = {"plantuml-diagram": uml_text}
                    results["errors"] = None
            except Exception:
                pass
        
        # Prepare special files for unified function
        special_files = None
        if diagram_text and "@startuml" in diagram_text and "@enduml" in diagram_text:
            special_files = {
                "plantuml_diagram": diagram_text
            }
            # Surface the path for orchestrator logging/downstream use
            results["puml_file"] = str(base_output_dir / "diagram.puml")
        
        # Use unified function to write all output files
        write_all_output_files(
            output_dir=base_output_dir,
            results=results,
            agent_type="lucim_plantuml_diagram_generator",
            base_name=base_name,
            model=self.model,
            timestamp=self.timestamp,
            reasoning_effort=self.reasoning_effort,
            step_number=step_number,
            special_files=special_files
        )

    def _extract_plantuml_text(self, data: Any) -> str:
        """
        Attempt to extract the PlantUML diagram text from the agent data structure.
        The method is defensive against variations in the response shape.
        
        New format (prioritized):
        {
          "plantuml-diagram": "@startuml\n...\n@enduml"
        }
        
        Or wrapped format:
        {
          "data": {
            "plantuml-diagram": "@startuml\n...\n@enduml"
          },
          "errors": null
        }
        
        Legacy formats are also supported for backward compatibility.
        """
        # Accept dict, list, or string structures and find the first PlantUML block
        if data is None:
            return ""
        
        # Handle string data (may be JSON string or raw PlantUML)
        if isinstance(data, str):
            # Try to parse as JSON first
            try:
                parsed = json.loads(data)
                return self._extract_plantuml_text(parsed)
            except (json.JSONDecodeError, TypeError):
                # Not JSON, check if it's raw PlantUML
                if "@startuml" in data and "@enduml" in data:
                    return data.strip()
                return ""
        
        # NEW FORMAT (prioritized): Check for "plantuml-diagram" key directly
        if isinstance(data, dict):
            # Direct "plantuml-diagram" key (new format)
            if "plantuml-diagram" in data:
                plantuml_text = data["plantuml-diagram"]
                if isinstance(plantuml_text, str) and "@startuml" in plantuml_text and "@enduml" in plantuml_text:
                    return plantuml_text.strip()
            
            # Wrapped format: data.plantuml-diagram
            if "data" in data and isinstance(data["data"], dict):
                data_node = data["data"]
                if "plantuml-diagram" in data_node:
                    plantuml_text = data_node["plantuml-diagram"]
                    if isinstance(plantuml_text, str) and "@startuml" in plantuml_text and "@enduml" in plantuml_text:
                        return plantuml_text.strip()
            
            # Legacy format: data.diagram.plantuml
            if "data" in data and isinstance(data["data"], dict):
                data_node = data["data"]
                if "diagram" in data_node and isinstance(data_node["diagram"], dict):
                    diagram_node = data_node["diagram"]
                    if "plantuml" in diagram_node and isinstance(diagram_node["plantuml"], str):
                        plantuml_text = diagram_node["plantuml"]
                        if "@startuml" in plantuml_text and "@enduml" in plantuml_text:
                            return plantuml_text.strip()
            
            # Legacy format: direct "diagram" key
            if "diagram" in data and isinstance(data["diagram"], dict):
                diagram_node = data["diagram"]
                if "plantuml" in diagram_node and isinstance(diagram_node["plantuml"], str):
                    plantuml_text = diagram_node["plantuml"]
                    if "@startuml" in plantuml_text and "@enduml" in plantuml_text:
                        return plantuml_text.strip()
        
        # Fallback: recursive search for PlantUML content
        def find_in_obj(obj: Any) -> str:
            # String directly containing plantuml
            if isinstance(obj, str) and "@startuml" in obj and "@enduml" in obj:
                return obj
            # Dict: look for likely keys
            if isinstance(obj, dict):
                # Check for plantuml-diagram key first
                if "plantuml-diagram" in obj:
                    val = obj["plantuml-diagram"]
                    if isinstance(val, str) and "@startuml" in val and "@enduml" in val:
                        return val
                # Then check other common keys
                for key in ("plantuml", "diagram", "uml", "content", "text"):
                    val = obj.get(key)
                    if isinstance(val, str) and "@startuml" in val and "@enduml" in val:
                        return val
                # Also scan nested values
                for val in obj.values():
                    found = find_in_obj(val)
                    if found:
                        return found
            # List: scan items
            if isinstance(obj, list):
                for item in obj:
                    found = find_in_obj(item)
                    if found:
                        return found
            return ""

        # Try recursive search on the whole data structure
        found = find_in_obj(data)
        if found:
            return found.strip()
        
        return ""


def main():
    """Main function for testing the agent."""
    import argparse
    
    parser = argparse.ArgumentParser(description="NetLogo PlantUML Writer Agent")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model to use (default: from config)")
    parser.add_argument("--base-name", required=True, help="Base name for the input files")
    parser.add_argument("--timestamp", help="External timestamp to use")
    parser.add_argument("--step", type=int, help="Step number for output files")
    
    args = parser.parse_args()
    
    # Create agent
    agent = LUCIMPlantUMLDiagramGeneratorAgent(args.model, args.timestamp)
    
    # Load input files
    scenarios_file = OUTPUT_DIR / f"{args.base_name}_{args.timestamp or agent.timestamp}_{args.model}_3_scenarios.json"
    
    if not scenarios_file.exists():
        print(f"Error: Scenarios file not found: {scenarios_file}")
        return
    
    # Load the data
    try:
        with open(scenarios_file, "r", encoding="utf-8") as f:
            scenarios_data = json.load(f)
            
    except Exception as e:
        print(f"Error loading scenarios file: {e}")
        return
    
    # Generate PlantUML diagrams
    print(f"[PlantUMLWriter] Generating PlantUML diagrams for {args.base_name}...")
    results = agent.generate_plantuml_diagrams(scenarios_data, [])
    
    # Save results
    agent.save_results(results, args.base_name, args.model, args.step)
    
    # Print summary
    if results.get("data"):
        print(f"[PlantUMLWriter] Successfully generated PlantUML diagrams:")
        try:
            # Expect a list of {"diagram": {...}}
            items = results["data"] if isinstance(results["data"], list) else []
            for idx, item in enumerate(items):
                if isinstance(item, dict):
                    diag = item.get("diagram", {})
                    if isinstance(diag, dict):
                        print(f"  - Diagram {idx+1}: {diag.get('name', 'Unnamed')}")
        except Exception:
            pass
    else:
        print(f"[PlantUMLWriter] Failed to generate PlantUML diagrams")
        if results.get("errors"):
            for error in results["errors"]:
                print(f"  Error: {error}")

if __name__ == "__main__":
    main() 

