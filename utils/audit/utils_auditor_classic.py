import json
from typing import List, Tuple, Dict, Any, Optional


def _build_concrete_violation_context(
    rule_id: str,
    violation: Dict[str, Any],
    rule_description: Optional[str] = None
) -> str:
    """
    Build a concrete violation context string similar to violation evidence.
    
    Args:
        rule_id: Full rule ID (e.g., "LOM8-INPUT-EVENTS-LIMITATION")
        violation: Violation dictionary with location, message, extracted_values
        rule_description: Optional rule description
    
    Returns:
        A concrete context string explaining the violation
    """
    location = violation.get("location", "").strip()
    message = violation.get("message") or violation.get("msg", "").strip()
    extracted = violation.get("extracted_values", {}) or {}
    
    # Extract short rule ID
    short_id = rule_id.split("-")[0] if "-" in rule_id else rule_id
    
    # Rule descriptions mapping
    rule_descriptions: Dict[str, str] = {
        "LOM8": "each actor must have at least one input event",
        "LOM9": "each actor must have at least one output event",
        "LOM4": "input events must be System → Actor",
        "LOM5": "output events must be Actor → System",
        "LOM1": "actor type names must be FirstCapitalLetterFormat, prefixed by 'Act'",
        "LOM2": "input event names must be in camelCase",
        "LOM3": "output event names must be in camelCase",
        "LOM6": "condition blocks structure (preF/preP optional arrays; postF required)",
        "LOM7": "postF required and non-empty, preF/preP optional arrays",
        "LSC3": "each actor must have at least one input event",
        "LSC4": "each actor must have at least one output event",
    }
    
    # Use provided description or lookup
    rule_desc = rule_description or rule_descriptions.get(short_id)
    
    # Build context components
    parts = []
    
    # Extract actor/event identifiers
    actor_type = extracted.get("actor_type") or extracted.get("actor_name")
    event_name = extracted.get("event_name") or extracted.get("event")
    actor_content = extracted.get("actor_content")
    
    # Extract location display name
    location_display = None
    if location and location != "N/A":
        if "." in location:
            parts_split = location.split(".")
            if len(parts_split) >= 2:
                location_display = parts_split[1]
        else:
            location_display = location
    
    # Use actor_type from location if not in extracted values
    if not actor_type and location_display:
        actor_type = location_display
    
    # Start with rule requirement
    if rule_desc:
        parts.append(f"Rule {rule_id} requires that {rule_desc}")
    else:
        parts.append(f"Rule {rule_id} is violated")
    
    # Add who/what violates it
    if actor_type:
        parts.append(f"Actor `{actor_type}` violates this rule")
    elif event_name:
        parts.append(f"Event `{event_name}` violates this rule")
    elif location_display:
        parts.append(f"Element at `{location_display}` violates this rule")
    
    # Add concrete evidence about what was found
    concrete_evidence = None
    if actor_content:
        try:
            actor_data = json.loads(actor_content) if isinstance(actor_content, str) else actor_content
            input_events = actor_data.get("input_events", {})
            output_events = actor_data.get("output_events", {})
            
            if isinstance(input_events, dict):
                input_count = len([k for k in input_events.keys() if k])
                output_count = len([k for k in output_events.keys() if k]) if isinstance(output_events, dict) else 0
                
                if input_count == 0 and output_count > 0:
                    output_names = list(output_events.keys())[:2]
                    output_list = ", ".join(f"`{name}`" for name in output_names)
                    if len(output_events) > 2:
                        output_list += f" (and {len(output_events) - 2} more)"
                    concrete_evidence = f"because it has zero input events (`input_events: {{}}`), while it has output events ({output_list})"
                elif input_count == 0:
                    concrete_evidence = f"because it has zero input events (`input_events: {{}}`)"
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass
    
    if concrete_evidence:
        parts.append(concrete_evidence)
    elif message and message.strip() and message not in " ".join(parts):
        parts.append(f"({message})")
    
    # Add location context if not already mentioned
    if location_display and location_display != actor_type:
        parts.append(f"at location `{location_display}`")
    
    # Add context (operation model/scenario/diagram)
    context_type = "operation model"
    if short_id.startswith("LSC"):
        context_type = "scenario"
    elif short_id.startswith("LDR"):
        context_type = "diagram"
    
    if context_type not in " ".join(parts).lower():
        parts.append(f"in the {context_type}")
    
    context_str = ". ".join(parts)
    if not context_str.endswith("."):
        context_str += "."
    
    return context_str


def build_rule_ids_and_fix_suggestions(
    violations_list: list,
    rule_id_key: str,
    context: str,
) -> Tuple[List[str], List[str]]:
    """
    Generic helper to extract non-compliant rule IDs and human readable
    fix suggestions from a list of violations.

    - Non-compliant rule IDs (deduplicated and sorted) are returned as the
      first element of the tuple.
    - Fix suggestions are returned as the second element; each suggestion is
      a short English sentence suitable for the "Fix Suggestions" section.

    The "context" argument is used to slightly adapt wording per stage
    (for example: "operation model", "scenario", "diagram").
    """
    if not isinstance(violations_list, list):
        return [], []

    # Collect rule ids
    rule_ids = sorted(
        list(
            {
                v.get(rule_id_key)
                for v in violations_list
                if isinstance(v, dict) and v.get(rule_id_key)
            }
        )
    )

    suggestions: List[str] = []

    for v in violations_list:
        if not isinstance(v, dict):
            continue
        rule_id = v.get(rule_id_key)
        if not rule_id:
            continue

        extracted = v.get("extracted_values", {}) or {}
        msg = v.get("message") or v.get("msg") or ""

        # Build concrete violation context (similar to violation evidence)
        concrete_context = _build_concrete_violation_context(rule_id, v)
        
        # Build the fix suggestion part (original logic)
        bits: List[str] = []

        # Try to surface some generic location information when available
        line_num = v.get("line")
        if isinstance(line_num, int):
            bits.append(f"at line {line_num}")
        elif isinstance(line_num, str) and line_num and line_num != "?":
            bits.append(f"at line {line_num}")

        location = v.get("location")
        if location and "line" not in (location or "").lower():
            bits.append(f"in location {location}")

        # Reuse common extracted keys when present
        message_index = extracted.get("message_index")
        if message_index is not None:
            bits.append(f"for message_index={message_index}")

        event_name = extracted.get("event_name") or extracted.get("event")
        if event_name:
            bits.append(f"for event {event_name}")

        actor_name = extracted.get("actor_name")
        if actor_name:
            bits.append(f"for actor {actor_name}")

        element_name = extracted.get("element_name")
        if element_name:
            bits.append(f"for element {element_name}")

        expected_params = extracted.get("expected_params")
        actual_params = extracted.get("actual_params")
        if expected_params is not None and actual_params is not None:
            bits.append(f"expected {expected_params} but found {actual_params}")

        # Fallback to any remaining extracted values when nothing else was captured
        if not bits and extracted:
            other_values = ", ".join(
                f"{k}={v}" for k, v in extracted.items()
            )
            bits.append(f"with details {other_values}")

        # Include the message if it adds information
        core = ", ".join(bits) if bits else ""
        if msg and msg not in core:
            if core:
                core = f"{core}; {msg}"
            else:
                core = msg

        # Build the fix suggestion part
        if core:
            fix_part = (
                f"For rule {rule_id} in the {context}, {core}. "
                "Update the model so that it complies with this rule."
            )
        else:
            fix_part = (
                f"For rule {rule_id} in the {context}, update the model "
                "so that it complies with this rule."
            )
        
        # Combine concrete context with fix suggestion
        # Remove trailing period from concrete_context if present, then add space and fix_part
        concrete_context_clean = concrete_context.rstrip(".")
        suggestion = f"{concrete_context_clean}. {fix_part}"

        suggestions.append(suggestion)

    return rule_ids, suggestions


