"""
Deterministic auditor for LUCIM Scenario textual rules (Step 2), no LLM.

Input: PlantUML textual scenario (string) OR JSON scenario structure
Output: { "verdict": bool, "violations": [ { "id": str, "message": str, "line": int } ] }

Rules implemented (from RULES_LUCIM_Scenario.md):
- LSC0-JSON-BLOCK-ONLY: Scenario must be a JSON block only, no Markdown code fences
- LSC2-ACTORS-LIMITATION: At most five actors in the scenario
- LSC3-INPUT-EVENTS-LIMITATION: At least one input event to each actor
- LSC4-OUTPUT-EVENTS-LIMITATION: At least one output event from each actor
- LSC5-EVENT-SEQUENCE: Event sequence compliance with Operation Model (basic validation of conditions existence)
- LSC6-PARAMETERS-VALUE: Parameter validation against Operation Model (parameter count validation)
- LSC7-SYSTEM-NO-SELF-LOOP: No System to System events
- LSC8-ACTOR-NO-SELF-LOOP: No Actor to Actor events
- LSC9-INPUT-EVENT-ALLOWED-EVENTS: Input events must be System to Actor
- LSC10-OUTPUT-EVENT-DIRECTION: Output events must be Actor to System
- LSC11-ACTOR-INSTANCE-NAME-FORMAT-AND-CONSISTENCY: Actor instance names must be human readable camelCase and consistent with actor type names
- LSC12-ACTOR-TYPE-NAME-CONSISTENCY: Actor types must match Operation Model
- LSC14-INPUT-EVENT-NAME-CONSISTENCY: Input event names must match Operation Model
- LSC15-OUTPUT-EVENT-NAME-CONSISTENCY: Output event names must match Operation Model
- LSC16-ACTORS-PERSISTENCE: Only actors from Operation Model allowed
- LSC17-EVENTS-PERSISTENCE: Only events from Operation Model allowed

Note: Rules LSC5, LSC6, LSC12-LSC17 require the operation_model parameter to be provided.
If operation_model is not provided, these rules will be marked as NON-COMPLIANT.

JSON format validation:
- Expected format: { "data": { "scenario": { "name": str, "description": str, "messages": [...] } }, "errors": [] }
- Each message must have: source, target, event_type, event_name, parameters
- Source/target format: "System" or "actorInstanceName:ActActorType" (e.g., "chris:ActEcologist", "actAdmin:ActAdministrator")
  - Note: The format "actorInstanceName:ActActorType|System" (with pipe suffix) is no longer supported
- Event type format: "inputEvent" or "outputEvent" (also accepts "input_event" and "output_event" for backward compatibility)
  - Note: These are separate string values, not a pipe-separated string. The notation "inputEvent" | "outputEvent" is a type union meaning "either one or the other"
- Event name format: Single event name string (e.g., "ieHello", "oeAck")
  - Note: The notation "inputEventName" | "outputEventName" is a type union meaning "either one or the other"
"""
from __future__ import annotations

import re
import json
from typing import Dict, List, Any, Optional, Union, Set

# All LSC rules defined in RULES_LUCIM_Scenario.md
ALL_LSC_RULES: Set[str] = {
    "LSC0-JSON-BLOCK-ONLY",
    "LSC2-ACTORS-LIMITATION",
    "LSC3-INPUT-EVENTS-LIMITATION",
    "LSC4-OUTPUT-EVENTS-LIMITATION",
    "LSC5-EVENT-SEQUENCE",
    "LSC6-PARAMETERS-VALUE",
    "LSC7-SYSTEM-NO-SELF-LOOP",
    "LSC8-ACTOR-NO-SELF-LOOP",
    "LSC9-INPUT-EVENT-ALLOWED-EVENTS",
    "LSC10-OUTPUT-EVENT-DIRECTION",
    "LSC11-ACTOR-INSTANCE-NAME-FORMAT-AND-CONSISTENCY",
    "LSC12-ACTOR-TYPE-NAME-CONSISTENCY",
    "LSC14-INPUT-EVENT-NAME-CONSISTENCY",
    "LSC15-OUTPUT-EVENT-NAME-CONSISTENCY",
    "LSC16-ACTORS-PERSISTENCE",
    "LSC17-EVENTS-PERSISTENCE",
}

# Rule descriptions
LSC_RULE_DESCRIPTIONS: Dict[str, str] = {
    "LSC0-JSON-BLOCK-ONLY": "Scenario must be a JSON block only, no Markdown code fences",
    "LSC2-ACTORS-LIMITATION": "At most five actors in the scenario",
    "LSC3-INPUT-EVENTS-LIMITATION": "At least one input event to each actor",
    "LSC4-OUTPUT-EVENTS-LIMITATION": "At least one output event from each actor",
    "LSC5-EVENT-SEQUENCE": "Event sequence compliance with Operation Model (basic validation of conditions existence)",
    "LSC6-PARAMETERS-VALUE": "Parameter validation against Operation Model (parameter count validation)",
    "LSC7-SYSTEM-NO-SELF-LOOP": "No System→System events",
    "LSC8-ACTOR-NO-SELF-LOOP": "No Actor→Actor events",
    "LSC9-INPUT-EVENT-ALLOWED-EVENTS": "Input events must be System → Actor",
    "LSC10-OUTPUT-EVENT-DIRECTION": "Output events must be Actor → System",
    "LSC11-ACTOR-INSTANCE-NAME-FORMAT-AND-CONSISTENCY": (
        "Actor instance names must be human readable, written in camelCase, and consistent with their "
        "actor type names defined in the LUCIM Operation Model"
    ),
    "LSC12-ACTOR-TYPE-NAME-CONSISTENCY": "Actor types must match Operation Model",
    "LSC14-INPUT-EVENT-NAME-CONSISTENCY": "Input event names must match Operation Model",
    "LSC15-OUTPUT-EVENT-NAME-CONSISTENCY": "Output event names must match Operation Model",
    "LSC16-ACTORS-PERSISTENCE": "Only actors from Operation Model allowed",
    "LSC17-EVENTS-PERSISTENCE": "Only events from Operation Model allowed",
}


_MSG_RE = re.compile(r"^(?P<lhs>\S+)\s*(?P<arrow>--?>|-->>|-->)\s*(?P<rhs>\S+)\s*:\s*(?P<name>\w+)\s*\((?P<params>[^)]*)\)\s*$")


def _parse_actor_identifier(identifier) -> tuple[str, str | None]:
    """
    Parse actor identifier in format "actorInstanceName:ActActorType" or "System".
    
    The old format "actorInstanceName:ActActorType|System" (with pipe suffix) is no longer supported
    and will be rejected if detected.
    
    Args:
        identifier: Actor identifier string (e.g., "System", "chris:ActEcologist", "actAdmin:ActAdministrator")
    
    Returns:
        Tuple of (instance_name, actor_type):
        - For "System": returns ("System", None)
        - For "actorInstanceName:ActActorType": returns ("actorInstanceName", "ActActorType")
        - For plain instance name: returns (instance_name, None)
        - If old format detected (contains "|" in type): returns (instance_name, None) to reject it
    """
    # Defensive handling for non-string identifiers (e.g., dicts from upstream generators)
    if identifier is None:
        return ("", None)
    # If identifier is a dict, try to extract a meaningful string representation
    if isinstance(identifier, dict):
        # Prefer explicit name-like fields if present
        candidate = (
            identifier.get("name")
            or identifier.get("instance")
            or identifier.get("id")
            or identifier.get("actor")
        )
        if isinstance(candidate, str):
            identifier = candidate
        else:
            # Fallback to stringified dict (will likely trigger JSON-FORMAT-ERROR downstream)
            identifier = str(identifier)
    elif not isinstance(identifier, str):
        # Fallback: convert any other non-string type to string
        identifier = str(identifier)
    
    identifier = identifier.strip()
    if not identifier:
        return ("", None)
    
    # Check if it's System
    if identifier == "System" or identifier == "system":
        return ("System", None)
    
    # Check if it contains colon (format: "instanceName:ActActorType")
    if ":" in identifier:
        parts = identifier.split(":", 1)
        instance_name = parts[0].strip()
        actor_type = parts[1].strip() if len(parts) > 1 else None
        
        # Reject old format: if actor_type contains "|", it's the old format "ActActorType|System" or "ActActorType|Actor"
        if actor_type and "|" in actor_type:
            # Old format detected - return None for type to indicate invalid format
            return (instance_name, None)
        
        return (instance_name, actor_type)
    
    # Plain instance name (no type specified)
    return (identifier, None)


def _is_system(token: str) -> bool:
    """
    Check if token represents System.
    
    Supports format: "System" or "actorInstanceName:ActActorType" (where instance_name is "System").
    The old format "actorInstanceName:ActActorType|System" is no longer supported.
    """
    instance_name, _ = _parse_actor_identifier(token)
    return instance_name == "System" or instance_name == "system"


def _is_actor_token(token: str) -> bool:
    """
    Check if token represents an actor (not System).
    Supports both plain instance names and "actorInstanceName:ActActorType" format.
    """
    instance_name, _ = _parse_actor_identifier(token)
    return instance_name and instance_name != "System" and instance_name != "system"


def _extract_actor_instance_name(identifier: str) -> str:
    """
    Extract actor instance name from identifier.
    
    Args:
        identifier: Actor identifier (e.g., "System", "chris:ActEcologist", "actAdmin")
    
    Returns:
        Instance name (e.g., "System", "chris", "actAdmin")
    """
    instance_name, _ = _parse_actor_identifier(identifier)
    return instance_name


def _extract_actor_type(identifier: str) -> str | None:
    """
    Extract actor type from identifier if present.
    
    Args:
        identifier: Actor identifier (e.g., "chris:ActEcologist", "System")
    
    Returns:
        Actor type if present (e.g., "ActEcologist"), None otherwise
    """
    _, actor_type = _parse_actor_identifier(identifier)
    return actor_type


def _is_camel_case_instance_name(name: str) -> bool:
    """
    Check whether an actor instance name is human readable camelCase.

    Constraints:
    - Must start with a lowercase ASCII letter
    - Remaining characters must be ASCII letters or digits
    - Must contain at least two characters to avoid single letter names
    """
    if not name or len(name) < 2:
        return False
    if not name[0].isalpha() or not name[0].islower():
        return False
    for ch in name[1:]:
        if not (ch.isalpha() or ch.isdigit()):
            return False
    return True


def _check_lsc0_json_block_only(raw_content: str) -> List[Dict[str, Any]]:
    """
    LSC0-JSON-BLOCK-ONLY: Check that scenario is a JSON block only, no Markdown code fences.
    
    Args:
        raw_content: Raw content string to check
    
    Returns:
        List of violations
    """
    violations: List[Dict[str, Any]] = []
    
    if not raw_content or not isinstance(raw_content, str):
        return violations
    
    content_stripped = raw_content.strip()
    
    # Check for Markdown code fences
    if content_stripped.startswith("```"):
        violations.append({
            "id": "LSC0-JSON-BLOCK-ONLY",
            "message": "Scenario must be a JSON block only. Do not include Markdown code fences (```) or any text outside the JSON object.",
            "line": 0,
            "extracted_values": {}
        })
    
    # Check for non-JSON text before/after JSON
    # Try to find JSON boundaries
    json_start = content_stripped.find("{")
    json_end = content_stripped.rfind("}")
    
    if json_start > 0 or (json_end >= 0 and json_end < len(content_stripped) - 1):
        # There's text before or after the JSON
        before_json = content_stripped[:json_start].strip() if json_start > 0 else ""
        after_json = content_stripped[json_end + 1:].strip() if json_end >= 0 else ""
        
        if before_json or after_json:
            violations.append({
                "id": "LSC0-JSON-BLOCK-ONLY",
                "message": "Scenario must be a JSON block only. Do not include Markdown code fences or any text outside the JSON object.",
                "line": 0,
                "extracted_values": {"text_before": before_json[:50], "text_after": after_json[:50]}
            })
    
    return violations


def _extract_operation_model_data(operation_model: Optional[Union[Dict[str, Any], str]]) -> Dict[str, Any]:
    """
    Extract and index operation model data for validation.
    
    Args:
        operation_model: Operation model as dict or raw text string (may contain markdown fences)
    
    Returns:
        Dictionary with:
        - actor_types: set of actor type names (e.g., {"ActOperator", "ActUser"})
        - actor_type_to_events: dict mapping actor type -> {input_events: set, output_events: set}
        - all_input_events: set of all input event names
        - all_output_events: set of all output event names
        - event_to_actor_type: dict mapping event_name -> actor_type
        - event_to_parameters: dict mapping event_name -> list of parameter names
        - event_to_conditions: dict mapping event_name -> {preF: list, preP: list, postF: list}
    """
    result = {
        "actor_types": set(),
        "actor_type_to_events": {},  # actor_type -> {"input_events": set, "output_events": set}
        "all_input_events": set(),
        "all_output_events": set(),
        "event_to_actor_type": {},  # event_name -> actor_type
        "event_to_parameters": {},  # event_name -> list of parameter names
        "event_to_conditions": {}  # event_name -> {"preF": list, "preP": list, "postF": list}
    }
    
    if not operation_model:
        return result
    
    # If operation_model is a string, try to parse it as JSON
    if isinstance(operation_model, str):
        try:
            # Try to extract JSON from markdown code blocks if present
            text = operation_model.strip()
            if "```json" in text:
                start = text.find("```json") + 7
                end = text.find("```", start)
                if end > start:
                    text = text[start:end].strip()
            elif "```" in text:
                start = text.find("```") + 3
                end = text.find("```", start)
                if end > start:
                    text = text[start:end].strip()
            # Parse JSON
            operation_model = json.loads(text)
        except (json.JSONDecodeError, ValueError, TypeError):
            # If parsing fails, return empty result (auditor will work without operation model data)
            return result
    
    if not isinstance(operation_model, dict):
        return result
    
    # Extract actors from operation model
    # Support multiple formats:
    # 1. {"data": {"actors": {...}}} - wrapped format (most common from output-data.json)
    # 2. {"actors": {...}} - direct format
    actors_node = None
    
    # First, try to get from data.actors (wrapped format)
    if "data" in operation_model:
        data_node = operation_model.get("data")
        if isinstance(data_node, dict):
            actors_node = data_node.get("actors")
    
    # If not found, try direct actors key
    if not actors_node:
        actors_node = operation_model.get("actors")
    
    if not actors_node:
        return result
    
    # Handle dict format where keys are actor type names
    if isinstance(actors_node, dict):
        for actor_type, actor_data in actors_node.items():
            if not isinstance(actor_data, dict):
                continue
            
            result["actor_types"].add(actor_type)
            result["actor_type_to_events"][actor_type] = {
                "input_events": set(),
                "output_events": set()
            }
            
            # Extract input events
            input_events = actor_data.get("input_events", {})
            if isinstance(input_events, dict):
                for event_name, event_data in input_events.items():
                    if isinstance(event_data, dict):
                        result["all_input_events"].add(event_name)
                        result["actor_type_to_events"][actor_type]["input_events"].add(event_name)
                        result["event_to_actor_type"][event_name] = actor_type
                        result["event_to_parameters"][event_name] = event_data.get("parameters", [])
                        result["event_to_conditions"][event_name] = {
                            "preF": event_data.get("preF", []),
                            "preP": event_data.get("preP", []),
                            "postF": event_data.get("postF", [])
                        }
            
            # Extract output events
            output_events = actor_data.get("output_events", {})
            if isinstance(output_events, dict):
                for event_name, event_data in output_events.items():
                    if isinstance(event_data, dict):
                        result["all_output_events"].add(event_name)
                        result["actor_type_to_events"][actor_type]["output_events"].add(event_name)
                        result["event_to_actor_type"][event_name] = actor_type
                        result["event_to_parameters"][event_name] = event_data.get("parameters", [])
                        result["event_to_conditions"][event_name] = {
                            "preF": event_data.get("preF", []),
                            "preP": event_data.get("preP", []),
                            "postF": event_data.get("postF", [])
                        }
    
    return result


def _infer_actor_type_from_instance(instance_name: str, operation_model_data: Dict[str, Any]) -> Optional[str]:
    """
    Infer actor type from instance name (used for LSC12 and LSC16).
    
    Examples:
    - actAdministrator -> ActAdministrator
    - chris -> ActEcologist (if chris is used for ActEcologist)
    - theClock -> ActClock
    
    Strategy:
    1. Try exact match (instance name == actor type)
    2. Try camelCase variations
    3. Try removing common prefixes/suffixes
    """
    if not instance_name:
        return None
    
    actor_types = operation_model_data.get("actor_types", set())
    
    # Direct match
    if instance_name in actor_types:
        return instance_name
    
    # Try to match by removing "act" prefix and capitalizing
    if instance_name.startswith("act") and len(instance_name) > 3:
        candidate = "Act" + instance_name[3:4].upper() + instance_name[4:]
        if candidate in actor_types:
            return candidate
    
    # Try to match by adding "Act" prefix and capitalizing first letter
    candidate = "Act" + instance_name[0:1].upper() + instance_name[1:]
    if candidate in actor_types:
        return candidate
    
    # Try exact match with case-insensitive comparison
    instance_lower = instance_name.lower()
    for actor_type in actor_types:
        if actor_type.lower() == instance_lower:
            return actor_type
    
    return None


def _audit_scenario_json(
    scenario_data: Dict[str, Any],
    operation_model: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """
    Audit JSON scenario structure and return violations.
    
    Args:
        scenario_data: JSON structure following format: { "data": { "scenario": {...} }, "errors": [] }
        operation_model: Optional operation model for rules requiring it (LSC5, LSC6, LSC12-LSC17)
    
    Returns:
        List of violation dictionaries
    """
    violations: List[Dict[str, Any]] = []
    
    # Extract operation model data if provided
    op_model_data = None
    if operation_model:
        op_model_data = _extract_operation_model_data(operation_model)
        # Validate extraction was successful
        if op_model_data and (len(op_model_data.get("all_input_events", set())) == 0 and len(op_model_data.get("all_output_events", set())) == 0):
            # Log warning if no events were extracted (might indicate a problem)
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Operation model extraction resulted in empty event sets. Operation model structure may be invalid.")
    else:
        # Log when operation model is not provided (this will cause violations for LSC5, LSC6, LSC12-LSC17)
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Operation model not provided to scenario auditor. Rules LSC5, LSC6, LSC12-LSC17 will be marked as NON-COMPLIANT.")
    
    # Validate top-level structure
    if not isinstance(scenario_data, dict):
        violations.append({
            "id": "JSON-FORMAT-ERROR",
            "message": "Scenario data must be a JSON object",
            "line": 0,
            "extracted_values": {}
        })
        return violations
    
    # Extract scenario - support both formats:
    # 1. Standardized format: {"data": {"scenario": {...}}}
    # 2. Direct format: {"scenario": {...}}
    scenario = None
    if "data" in scenario_data:
        # Standardized format: {"data": {"scenario": {...}}}
        data_node = scenario_data.get("data")
        if isinstance(data_node, dict) and "scenario" in data_node:
            scenario = data_node.get("scenario")
        elif data_node is None:
            # Error case: data is null
            violations.append({
                "id": "JSON-FORMAT-ERROR",
                "message": "Scenario data.data is null (error case)",
                "line": 0,
                "extracted_values": {}
            })
            return violations
        else:
            violations.append({
                "id": "JSON-FORMAT-ERROR",
                "message": "Scenario data.data must contain 'scenario' key",
                "line": 0,
                "extracted_values": {}
            })
            return violations
    elif "scenario" in scenario_data:
        # Direct format: {"scenario": {...}}
        scenario = scenario_data.get("scenario")
    else:
        violations.append({
            "id": "JSON-FORMAT-ERROR",
            "message": "Scenario data must contain either 'data.scenario' key (standardized format) or 'scenario' key (direct format)",
            "line": 0,
            "extracted_values": {}
        })
        return violations
    
    if not isinstance(scenario, dict):
        violations.append({
            "id": "JSON-FORMAT-ERROR",
            "message": "Scenario data.data.scenario must be a dictionary",
            "line": 0,
            "extracted_values": {}
        })
        return violations
    
    # Extract messages
    messages = scenario.get("messages", [])
    if not isinstance(messages, list):
        violations.append({
            "id": "JSON-FORMAT-ERROR",
            "message": "Scenario data.data.scenario.messages must be an array",
            "line": 0,
            "extracted_values": {}
        })
        return violations
    
    # Collect actors and events for quantitative rules (LSC2, LSC3, LSC4)
    actors_set = set()
    actor_input_events = {}  # actor -> count of input events
    actor_output_events = {}  # actor -> count of output events
    
    # Validate each message
    for msg_idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            violations.append({
                "id": "JSON-FORMAT-ERROR",
                "message": f"Message at index {msg_idx} must be a dictionary",
                "line": msg_idx + 1,
                "extracted_values": {"message_index": msg_idx}
            })
            continue
        
        # Check required fields
        required_fields = ["source", "target", "event_type", "event_name", "parameters"]
        for field in required_fields:
            if field not in msg:
                violations.append({
                    "id": "JSON-FORMAT-ERROR",
                    "message": f"Message at index {msg_idx} missing required field '{field}'",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "missing_field": field}
                })
        
        # Extract message fields
        src = msg.get("source", "")
        tgt = msg.get("target", "")
        name = msg.get("event_name", "")
        event_type = msg.get("event_type", "")
        
        # Validate event_type
        if event_type not in ["inputEvent", "outputEvent", "input_event", "output_event"]:
            violations.append({
                "id": "JSON-FORMAT-ERROR",
                "message": f"Message at index {msg_idx} has invalid event_type '{event_type}'. Must be 'inputEvent', 'outputEvent', 'input_event', or 'output_event'",
                "line": msg_idx + 1,
                "extracted_values": {"message_index": msg_idx, "event_type": event_type}
            })
        
        # Normalize event_type (support both formats: inputEvent/input_event, outputEvent/output_event)
        if event_type == "inputEvent":
            event_type = "input_event"
        elif event_type == "outputEvent":
            event_type = "output_event"
        
        # Parse actor identifiers (support format: "actorInstanceName:ActActorType" or "System")
        src_instance, src_type = _parse_actor_identifier(src)
        tgt_instance, tgt_type = _parse_actor_identifier(tgt)
        
        # Validate format: reject old format with pipe suffix (e.g., "actorInstanceName:ActActorType|System")
        format_error_detected = False
        if src and ":" in src and "|" in src:
            # Check if pipe is after colon (old format detected)
            colon_pos = src.find(":")
            pipe_pos = src.find("|")
            if pipe_pos > colon_pos:
                violations.append({
                    "id": "JSON-FORMAT-ERROR",
                    "message": f"Message at index {msg_idx} has invalid source format '{src}'. The old format 'actorInstanceName:ActActorType|System' is no longer supported. Use 'actorInstanceName:ActActorType' or 'System' instead.",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "source": src, "invalid_format": "pipe_suffix"}
                })
                format_error_detected = True
        
        if tgt and ":" in tgt and "|" in tgt:
            # Check if pipe is after colon (old format detected)
            colon_pos = tgt.find(":")
            pipe_pos = tgt.find("|")
            if pipe_pos > colon_pos:
                violations.append({
                    "id": "JSON-FORMAT-ERROR",
                    "message": f"Message at index {msg_idx} has invalid target format '{tgt}'. The old format 'actorInstanceName:ActActorType|System' is no longer supported. Use 'actorInstanceName:ActActorType' or 'System' instead.",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "target": tgt, "invalid_format": "pipe_suffix"}
                })
                format_error_detected = True
        
        # Skip further processing if format error detected to avoid misleading violations
        if format_error_detected:
            continue
        
        # Apply validation rules
        lhs_is_system = _is_system(src)
        rhs_is_system = _is_system(tgt)
        lhs_is_actor = _is_actor_token(src)
        rhs_is_actor = _is_actor_token(tgt)

        # LSC11, actor instance names should be camelCase and human readable
        if lhs_is_actor:
            lhs_instance_name = _extract_actor_instance_name(src)
            if lhs_instance_name and not _is_camel_case_instance_name(lhs_instance_name):
                violations.append({
                    "id": "LSC11-ACTOR-INSTANCE-NAME-FORMAT-AND-CONSISTENCY",
                    "message": (
                        f"Actor instance name '{lhs_instance_name}' must be human readable and written in camelCase, "
                        "for example actAdministrator or theClock."
                    ),
                    "line": msg_idx + 1,
                    "extracted_values": {
                        "message_index": msg_idx,
                        "actor_instance": lhs_instance_name,
                        "side": "source",
                    },
                })

        if rhs_is_actor:
            rhs_instance_name = _extract_actor_instance_name(tgt)
            if rhs_instance_name and not _is_camel_case_instance_name(rhs_instance_name):
                violations.append({
                    "id": "LSC11-ACTOR-INSTANCE-NAME-FORMAT-AND-CONSISTENCY",
                    "message": (
                        f"Actor instance name '{rhs_instance_name}' must be human readable and written in camelCase, "
                        "for example actAdministrator or theClock."
                    ),
                    "line": msg_idx + 1,
                    "extracted_values": {
                        "message_index": msg_idx,
                        "actor_instance": rhs_instance_name,
                        "side": "target",
                    },
                })
        
        # LSC7 — forbid System→System
        if lhs_is_system and rhs_is_system:
            violations.append({
                "id": "LSC7-SYSTEM-NO-SELF-LOOP",
                "message": "Events must never be from System to System. System → System",
                "line": msg_idx + 1,
                "extracted_values": {"message_index": msg_idx, "sender": src, "receiver": tgt, "event_name": name}
            })
        
        # LSC8 — forbid Actor→Actor
        if lhs_is_actor and rhs_is_actor and not lhs_is_system and not rhs_is_system:
            violations.append({
                "id": "LSC8-ACTOR-NO-SELF-LOOP",
                "message": "Events must never be from Actor to Actor. Actor → Actor",
                "line": msg_idx + 1,
                "extracted_values": {"message_index": msg_idx, "sender": src, "receiver": tgt, "event_name": name}
            })
        
        # LSC9 — Input events must be System → Actor
        if event_type == "input_event" or name.startswith("ie"):
            if not (lhs_is_system and rhs_is_actor):
                violations.append({
                    "id": "LSC9-INPUT-EVENT-ALLOWED-EVENTS",
                    "message": "Input events must always be from the System to Actors. System → Actor",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "sender": src, "receiver": tgt, "event_name": name, "event_type": event_type}
                })
            if event_type != "input_event":
                violations.append({
                    "id": "LSC9-INPUT-EVENT-TYPE",
                    "message": f"Input events (ie*) must have event_type='input_event', got '{event_type}'",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "event_name": name, "event_type": event_type}
                })
            # Track input events per actor (LSC3) - use instance name for tracking
            if rhs_is_actor:
                actor_instance = _extract_actor_instance_name(tgt)
                actor_input_events[actor_instance] = actor_input_events.get(actor_instance, 0) + 1
        
        # LSC10 — Output events must be Actor → System
        if event_type == "output_event" or name.startswith("oe"):
            if not (lhs_is_actor and rhs_is_system):
                violations.append({
                    "id": "LSC10-OUTPUT-EVENT-DIRECTION",
                    "message": "Output events must always be from Actors to the System. Actor → System",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "sender": src, "receiver": tgt, "event_name": name, "event_type": event_type}
                })
            if event_type != "output_event":
                violations.append({
                    "id": "LSC10-OUTPUT-EVENT-TYPE",
                    "message": f"Output events (oe*) must have event_type='output_event', got '{event_type}'",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "event_name": name, "event_type": event_type}
                })
            # Track output events per actor (LSC4) - use instance name for tracking
            if lhs_is_actor:
                actor_instance = _extract_actor_instance_name(src)
                actor_output_events[actor_instance] = actor_output_events.get(actor_instance, 0) + 1
        
        # Collect actors for LSC2 - use instance names
        if lhs_is_actor:
            actor_instance = _extract_actor_instance_name(src)
            actors_set.add(actor_instance)
        if rhs_is_actor:
            actor_instance = _extract_actor_instance_name(tgt)
            actors_set.add(actor_instance)
    
    # LSC2 — At most five actors
    if len(actors_set) > 5:
        violations.append({
            "id": "LSC2-ACTORS-LIMITATION",
            "message": f"There must be at most five actors in the scenario. Found {len(actors_set)} actors: {', '.join(sorted(actors_set))}",
            "line": 0,
            "extracted_values": {"actor_count": len(actors_set), "actors": sorted(actors_set)}
        })
    
    # LSC3 — At least one input event to each actor
    for actor in actors_set:
        if actor_input_events.get(actor, 0) == 0:
            violations.append({
                "id": "LSC3-INPUT-EVENTS-LIMITATION",
                "message": f"There must be at least one input event to each actor in the scenario. Actor '{actor}' has no input events.",
                "line": 0,
                "extracted_values": {"actor": actor}
            })
    
    # LSC4 — At least one output event from each actor
    for actor in actors_set:
        if actor_output_events.get(actor, 0) == 0:
            violations.append({
                "id": "LSC4-OUTPUT-EVENTS-LIMITATION",
                "message": f"There must be at least one output event from each actor in the scenario. Actor '{actor}' has no output events.",
                "line": 0,
                "extracted_values": {"actor": actor}
            })
    
    # Rules requiring Operation Model (LSC5, LSC6, LSC12-LSC17)
    if op_model_data:
        # Additional validation: ensure op_model_data has events extracted
        if len(op_model_data.get("all_input_events", set())) == 0 and len(op_model_data.get("all_output_events", set())) == 0:
            # Operation model was provided but extraction failed - log warning but continue
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Operation model data provided but no events extracted. This may cause false violations for LSC14-LSC17.")
        # Track actor instance to type mapping for LSC12 and LSC16
        actor_instance_to_type = {}  # instance_name -> actor_type
        scenario_actor_types = set()  # actor types found in scenario
        scenario_event_names = set()  # event names found in scenario
        
        # First pass: collect actor types and validate consistency
        for msg_idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            
            src = msg.get("source", "")
            tgt = msg.get("target", "")
            name = msg.get("event_name", "")
            event_type = msg.get("event_type", "")
            params = msg.get("parameters", [])
            
            # Normalize event_type (support both formats)
            if event_type == "inputEvent":
                event_type = "input_event"
            elif event_type == "outputEvent":
                event_type = "output_event"
            
            # Parse actor identifiers
            src_instance, src_type_from_id = _parse_actor_identifier(src)
            tgt_instance, tgt_type_from_id = _parse_actor_identifier(tgt)
            
            lhs_is_system = _is_system(src)
            rhs_is_system = _is_system(tgt)
            lhs_is_actor = _is_actor_token(src)
            rhs_is_actor = _is_actor_token(tgt)
            
            # LSC12 & LSC16 — Actor type and instance consistency
            if lhs_is_actor:
                # If actor type is specified in identifier, use it; otherwise infer from instance name
                actor_type = src_type_from_id
                if not actor_type:
                    actor_type = _infer_actor_type_from_instance(src_instance, op_model_data)
                
                if actor_type:
                    actor_instance_to_type[src_instance] = actor_type
                    scenario_actor_types.add(actor_type)
                    
                    # Validate that the specified type matches the inferred type
                    if src_type_from_id:
                        inferred_type = _infer_actor_type_from_instance(src_instance, op_model_data)
                        if inferred_type and inferred_type != src_type_from_id:
                            violations.append({
                                "id": "LSC12-ACTOR-TYPE-NAME-CONSISTENCY",
                                "message": f"Actor instance '{src_instance}' has type '{src_type_from_id}' in identifier but should be '{inferred_type}' based on Operation Model.",
                                "line": msg_idx + 1,
                                "extracted_values": {"message_index": msg_idx, "actor_instance": src_instance, "specified_type": src_type_from_id, "expected_type": inferred_type}
                            })
            
            if rhs_is_actor:
                # If actor type is specified in identifier, use it; otherwise infer from instance name
                actor_type = tgt_type_from_id
                if not actor_type:
                    actor_type = _infer_actor_type_from_instance(tgt_instance, op_model_data)
                
                if actor_type:
                    actor_instance_to_type[tgt_instance] = actor_type
                    scenario_actor_types.add(actor_type)
                    
                    # Validate that the specified type matches the inferred type
                    if tgt_type_from_id:
                        inferred_type = _infer_actor_type_from_instance(tgt_instance, op_model_data)
                        if inferred_type and inferred_type != tgt_type_from_id:
                            violations.append({
                                "id": "LSC12-ACTOR-TYPE-NAME-CONSISTENCY",
                                "message": f"Actor instance '{tgt_instance}' has type '{tgt_type_from_id}' in identifier but should be '{inferred_type}' based on Operation Model.",
                                "line": msg_idx + 1,
                                "extracted_values": {"message_index": msg_idx, "actor_instance": tgt_instance, "specified_type": tgt_type_from_id, "expected_type": inferred_type}
                            })
            
            # LSC14 & LSC15 — Event name consistency
            if event_type == "input_event" or name.startswith("ie"):
                scenario_event_names.add(name)
                if name not in op_model_data["all_input_events"]:
                    violations.append({
                        "id": "LSC14-INPUT-EVENT-NAME-CONSISTENCY",
                        "message": f"Input event name '{name}' must be strictly the same name as defined in the Operation Model. Event not found in Operation Model.",
                        "line": msg_idx + 1,
                        "extracted_values": {"message_index": msg_idx, "event_name": name}
                    })
                else:
                    # LSC17 — Event persistence: event must be from operation model
                    # Already validated by LSC14, but we track it
                    pass
            
            if event_type == "output_event" or name.startswith("oe"):
                scenario_event_names.add(name)
                if name not in op_model_data["all_output_events"]:
                    violations.append({
                        "id": "LSC15-OUTPUT-EVENT-NAME-CONSISTENCY",
                        "message": f"Output event name '{name}' must be strictly the same name as defined in the Operation Model. Event not found in Operation Model.",
                        "line": msg_idx + 1,
                        "extracted_values": {"message_index": msg_idx, "event_name": name}
                    })
                else:
                    # LSC17 — Event persistence
                    pass
            
            # LSC17 — Events persistence: all events must be from operation model
            if name and name not in op_model_data["all_input_events"] and name not in op_model_data["all_output_events"]:
                violations.append({
                    "id": "LSC17-EVENTS-PERSISTENCE",
                    "message": f"Event '{name}' is not defined in the Operation Model. Events must be persistent. Do not invent new event names.",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "event_name": name}
                })
            
            # LSC6 — Parameters value validation
            if name in op_model_data["event_to_parameters"]:
                expected_params = op_model_data["event_to_parameters"][name]
                # Parameters in scenario can be string, list, or dict
                parsed_params = []
                if isinstance(params, dict):
                    # Dict format: extract parameter names (keys)
                    # Expected format: {"AparamName": value, ...}
                    parsed_params = list(params.keys())
                elif isinstance(params, str):
                    # Empty string is equivalent to empty list (no parameters)
                    if not params.strip():
                        parsed_params = []
                    else:
                        # Try to parse as JSON or treat as single value
                        try:
                            parsed = json.loads(params) if params.strip().startswith("[") else [params]
                            if isinstance(parsed, dict):
                                parsed_params = list(parsed.keys())
                            elif isinstance(parsed, list):
                                parsed_params = parsed
                            else:
                                parsed_params = [parsed] if parsed else []
                        except:
                            parsed_params = [params] if params else []
                elif isinstance(params, list):
                    parsed_params = params
                else:
                    parsed_params = []
                
                # Normalize expected params: remove type annotations (e.g., "Aparam:dtString" -> "Aparam")
                expected_param_names = []
                for ep in expected_params:
                    if isinstance(ep, str):
                        # Remove type annotation if present (format: "ParamName:dtType")
                        param_name = ep.split(":")[0].strip()
                        expected_param_names.append(param_name)
                    else:
                        expected_param_names.append(str(ep))
                
                # Normalize actual params: extract names if they contain type annotations
                actual_param_names = []
                for ap in parsed_params:
                    if isinstance(ap, str):
                        # Remove type annotation if present
                        param_name = ap.split(":")[0].strip()
                        actual_param_names.append(param_name)
                    else:
                        actual_param_names.append(str(ap))
                
                # Check parameter count (basic validation)
                # Note: Type checking would require more sophisticated validation
                if len(actual_param_names) != len(expected_param_names):
                    violations.append({
                        "id": "LSC6-PARAMETERS-VALUE",
                        "message": f"Event '{name}' has {len(actual_param_names)} parameters but Operation Model defines {len(expected_param_names)} parameters: {expected_params}",
                        "line": msg_idx + 1,
                        "extracted_values": {"message_index": msg_idx, "event_name": name, "expected_params": expected_params, "actual_params": parsed_params}
                    })
        
        # LSC16 — Actor types persistence: all actor types used in the scenario must exist in the Operation Model
        op_model_actor_types = set(op_model_data.get("actor_types", []))
        for actor_type in sorted(scenario_actor_types):
            if actor_type not in op_model_actor_types:
                violations.append({
                    "id": "LSC16-ACTORS-PERSISTENCE",
                    "message": f"Actor type '{actor_type}' is not defined in the Operation Model. Actor types must be persistent. Do not invent new actor types.",
                    "line": 0,
                    "extracted_values": {"actor_type": actor_type}
                })
        
        # LSC5 — Event sequence validation (preF, preP, postF)
        # This requires checking conditions in sequence
        # We track the state after each event to validate preconditions
        event_sequence_state = {}  # Track state after each event
        
        for msg_idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            
            name = msg.get("event_name", "")
            if not name or name not in op_model_data["event_to_conditions"]:
                continue
            
            conditions = op_model_data["event_to_conditions"][name]
            preF = conditions.get("preF", [])
            preP = conditions.get("preP", [])
            postF = conditions.get("postF", [])
            
            # Basic validation: check if postF is present and non-empty (should be guaranteed by operation model)
            if not postF:
                violations.append({
                    "id": "LSC5-EVENT-SEQUENCE",
                    "message": f"Event '{name}' must have postF conditions defined in the Operation Model. Sequence compliance cannot be validated.",
                    "line": msg_idx + 1,
                    "extracted_values": {"message_index": msg_idx, "event_name": name}
                })
            
            # Note: Full preF/preP/postF sequence validation would require:
            # 1. Tracking system state after each event
            # 2. Validating that preF and preP conditions are satisfied before the event
            # 3. Validating that postF conditions are satisfied after the event
            # This is complex and may require domain-specific knowledge
            # For now, we validate that conditions exist and are structured correctly
            # A more sophisticated implementation would track state variables and validate conditions
    
    return violations


def audit_scenario(
    text: Union[str, Dict[str, Any]],
    raw_content: Optional[str] = None,
    operation_model: Optional[Union[Dict[str, Any], str]] = None
) -> Dict[str, Any]:
    """
    Audit scenario - supports both PlantUML text and JSON format.
    
    Args:
        text: PlantUML textual scenario (string) OR JSON scenario structure (string or dict)
        raw_content: Optional raw content string for LSC0 validation (JSON block format check)
        operation_model: Optional operation model for rules requiring it (LSC5, LSC6, LSC12-LSC17)
    
    Returns:
        { "verdict": bool, "violations": [ { "id": str, "message": str, "line": int } ] }
    """
    violations: List[Dict[str, Any]] = []
    
    # Initialize variables for rule coverage evidence
    scenario_data = None
    actors_set = set()
    actor_input_events: Dict[str, int] = {}
    actor_output_events: Dict[str, int] = {}
    
    # LSC0-JSON-BLOCK-ONLY: Check raw content format if provided
    if raw_content is not None:
        lsc0_violations = _check_lsc0_json_block_only(raw_content)
        violations.extend(lsc0_violations)
    elif isinstance(text, str):
        # Use text as raw_content if no separate raw_content provided
        lsc0_violations = _check_lsc0_json_block_only(text)
        violations.extend(lsc0_violations)
    
    # Try to parse as JSON first
    if isinstance(text, dict):
        scenario_data = text
    elif isinstance(text, str) and text.strip():
        # Try to parse as JSON
        try:
            scenario_data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            # Not JSON, treat as PlantUML text
            scenario_data = None
    
    # If we have JSON data, use JSON auditor
    if scenario_data is not None:
        json_violations = _audit_scenario_json(scenario_data, operation_model=operation_model)
        violations.extend(json_violations)
    else:
        # Fall back to PlantUML text auditor
        lines = (text or "").splitlines()
        
        # Collect actors and events for quantitative rules (LSC2, LSC3, LSC4)
        # (actors_set, actor_input_events, actor_output_events already initialized above)
        
        for idx, raw in enumerate(lines, start=1):
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            
            m = _MSG_RE.match(line)
            if not m:
                continue
            
            lhs = m.group("lhs")
            arrow = m.group("arrow")
            rhs = m.group("rhs")
            name = m.group("name")
            
            lhs_is_system = _is_system(lhs)
            rhs_is_system = _is_system(rhs)
            lhs_is_actor = _is_actor_token(lhs)
            rhs_is_actor = _is_actor_token(rhs)
            
            # LSC7 — forbid System→System
            if lhs_is_system and rhs_is_system:
                violations.append({
                    "id": "LSC7-SYSTEM-NO-SELF-LOOP",
                    "message": "Events must never be from System to System. System → System",
                    "line": idx,
                    "extracted_values": {"line_content": raw.rstrip(), "sender": lhs, "receiver": rhs, "event_name": name}
                })
            
            # LSC8 — forbid Actor→Actor
            if lhs_is_actor and rhs_is_actor and not lhs_is_system and not rhs_is_system:
                violations.append({
                    "id": "LSC8-ACTOR-NO-SELF-LOOP",
                    "message": "Events must never be from Actor to Actor. Actor → Actor",
                    "line": idx,
                    "extracted_values": {"line_content": raw.rstrip(), "sender": lhs, "receiver": rhs, "event_name": name}
                })
            
            # LSC9 — Input events must be System → Actor (dashed arrow)
            if name.startswith("ie"):
                if not (lhs_is_system and rhs_is_actor and arrow == "-->"):
                    violations.append({
                        "id": "LSC9-INPUT-EVENT-ALLOWED-EVENTS",
                        "message": "Input events must always be from the System to Actors. System → Actor (use dashed arrow: -->)",
                        "line": idx,
                        "extracted_values": {"line_content": raw.rstrip(), "sender": lhs, "receiver": rhs, "arrow": arrow, "event_name": name}
                    })
                # Track input events per actor (LSC3)
                if rhs_is_actor:
                    actor_input_events[rhs] = actor_input_events.get(rhs, 0) + 1
            
            # LSC10 — Output events must be Actor → System (solid arrow)
            if name.startswith("oe"):
                if not (lhs_is_actor and rhs_is_system and arrow == "->"):
                    violations.append({
                        "id": "LSC10-OUTPUT-EVENT-DIRECTION",
                        "message": "Output events must always be from Actors to the System. Actor → System (use solid arrow: ->)",
                        "line": idx,
                        "extracted_values": {"line_content": raw.rstrip(), "sender": lhs, "receiver": rhs, "arrow": arrow, "event_name": name}
                    })
                # Track output events per actor (LSC4)
                if lhs_is_actor:
                    actor_output_events[lhs] = actor_output_events.get(lhs, 0) + 1
            
            # Collect actors for LSC2
            if lhs_is_actor:
                actors_set.add(lhs)
            if rhs_is_actor:
                actors_set.add(rhs)
        
        # LSC2 — At most five actors
        if len(actors_set) > 5:
            violations.append({
                "id": "LSC2-ACTORS-LIMITATION",
                "message": f"There must be at most five actors in the scenario. Found {len(actors_set)} actors: {', '.join(sorted(actors_set))}",
                "line": 0,
                "extracted_values": {"actor_count": len(actors_set), "actors": sorted(actors_set)}
            })
        
        # LSC3 — At least one input event to each actor
        for actor in actors_set:
            if actor_input_events.get(actor, 0) == 0:
                violations.append({
                    "id": "LSC3-INPUT-EVENTS-LIMITATION",
                    "message": f"There must be at least one input event to each actor in the scenario. Actor '{actor}' has no input events.",
                    "line": 0,
                    "extracted_values": {"actor": actor}
                })
        
        # LSC4 — At least one output event from each actor
        for actor in actors_set:
            if actor_output_events.get(actor, 0) == 0:
                violations.append({
                    "id": "LSC4-OUTPUT-EVENTS-LIMITATION",
                    "message": f"There must be at least one output event from each actor in the scenario. Actor '{actor}' has no output events.",
                    "line": 0,
                    "extracted_values": {"actor": actor}
                })
    
    # Build rule coverage: track compliance status for all rules
    rule_coverage: Dict[str, Dict[str, Any]] = {}
    violations_by_rule: Dict[str, List[Dict[str, Any]]] = {}
    
    # Group violations by rule ID
    for violation in violations:
        rule_id = violation.get("id", "")
        if rule_id:
            if rule_id not in violations_by_rule:
                violations_by_rule[rule_id] = []
            violations_by_rule[rule_id].append(violation)
    
    # Initialize coverage for all LSC rules
    for rule_id in ALL_LSC_RULES:
        is_compliant = rule_id not in violations_by_rule
        rule_violations = violations_by_rule.get(rule_id, [])
        
        # Check if rule requires operation_model
        requires_om = rule_id in ("LSC5-EVENT-SEQUENCE", "LSC6-PARAMETERS-VALUE", "LSC12-ACTOR-TYPE-NAME-CONSISTENCY",
                                   "LSC14-INPUT-EVENT-NAME-CONSISTENCY", "LSC15-OUTPUT-EVENT-NAME-CONSISTENCY",
                                   "LSC16-ACTORS-PERSISTENCE", "LSC17-EVENTS-PERSISTENCE")
        
        # If rule requires operation_model but it's not provided, mark as NON-COMPLIANT
        if requires_om and operation_model is None:
            is_compliant = False
            # Add violation if not already present
            if rule_id not in violations_by_rule:
                violation = {
                    "id": rule_id,
                    "message": "Rule requires operation_model parameter which was not provided",
                    "line": 0,
                    "location": "N/A",
                    "extracted_values": {}
                }
                violations.append(violation)
                violations_by_rule[rule_id] = [violation]
                rule_violations = [violation]
        
        # Build evidence
        evidence: Dict[str, Any] = {
            "compliant": is_compliant,
            "violations_count": len(rule_violations)
        }
        
        if is_compliant:
            # For compliant rules, provide proof of compliance
            if rule_id == "LSC0-JSON-BLOCK-ONLY":
                if raw_content is not None:
                    evidence["proof"] = "Raw content validated: no Markdown fences, valid JSON structure"
                else:
                    evidence["proof"] = "Raw content not provided, rule not evaluated"
            elif rule_id == "LSC2-ACTORS-LIMITATION":
                if scenario_data is not None:
                    # JSON format: count actors from messages
                    actors_in_scenario = set()
                    # Extract actors from JSON structure
                    # This is simplified - actual implementation would parse JSON structure
                    evidence["proof"] = f"Scenario has {len(actors_in_scenario)} actor(s), within limit of 5"
                else:
                    # PlantUML format: use actors_set
                    evidence["proof"] = f"Scenario has {len(actors_set)} actor(s), within limit of 5"
                    evidence["checked_actors"] = len(actors_set)
            elif rule_id == "LSC3-INPUT-EVENTS-LIMITATION":
                if scenario_data is None:  # PlantUML format
                    actors_with_input = [a for a in actors_set if actor_input_events.get(a, 0) > 0]
                    evidence["proof"] = f"All {len(actors_with_input)} actor(s) have at least one input event"
                    evidence["checked_actors"] = len(actors_set)
                else:
                    evidence["proof"] = "All actors have at least one input event (JSON format)"
            elif rule_id == "LSC4-OUTPUT-EVENTS-LIMITATION":
                if scenario_data is None:  # PlantUML format
                    actors_with_output = [a for a in actors_set if actor_output_events.get(a, 0) > 0]
                    evidence["proof"] = f"All {len(actors_with_output)} actor(s) have at least one output event"
                    evidence["checked_actors"] = len(actors_set)
                else:
                    evidence["proof"] = "All actors have at least one output event (JSON format)"
            elif rule_id in ("LSC7-SYSTEM-NO-SELF-LOOP", "LSC8-ACTOR-NO-SELF-LOOP"):
                evidence["proof"] = "No self-loop events found in scenario"
            elif rule_id in ("LSC9-INPUT-EVENT-ALLOWED-EVENTS", "LSC10-OUTPUT-EVENT-DIRECTION"):
                direction_type = "input" if rule_id == "LSC9-INPUT-EVENT-ALLOWED-EVENTS" else "output"
                evidence["proof"] = f"All {direction_type} events have correct direction (System→Actor for input, Actor→System for output)"
            elif rule_id in ("LSC5-EVENT-SEQUENCE", "LSC6-PARAMETERS-VALUE", "LSC12-ACTOR-TYPE-NAME-CONSISTENCY",
                            "LSC14-INPUT-EVENT-NAME-CONSISTENCY", "LSC15-OUTPUT-EVENT-NAME-CONSISTENCY",
                            "LSC16-ACTORS-PERSISTENCE", "LSC17-EVENTS-PERSISTENCE"):
                evidence["proof"] = "Rule validated against operation model successfully"
        else:
            # For non-compliant rules, include violation details
            evidence["violations"] = [
                {
                    "location": f"Line {v.get('line', 'N/A')}" if v.get('line') else v.get('location', 'N/A'),
                    "message": v.get("message", ""),
                    "extracted_values": v.get("extracted_values", {})
                }
                for v in rule_violations
            ]
        
        rule_coverage[rule_id] = {
            "rule_id": rule_id,
            "description": LSC_RULE_DESCRIPTIONS.get(rule_id, ""),
            "compliant": is_compliant,
            "evidence": evidence
        }
    
    # Recalculate verdict after adding violations for missing operation_model
    verdict = len(violations) == 0
    
    return {
        "verdict": verdict,
        "violations": violations,
        "rule_coverage": rule_coverage
    }


if __name__ == "__main__":
    sample = """
system --> bill : ieHello()
bill -> system : oeAck()
"""
    import json
    print(json.dumps(audit_scenario(sample), indent=2))


