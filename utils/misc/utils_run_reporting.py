#!/usr/bin/env python3
"""
Markdown report generation utilities for mistralai/codestral runs.

This module parses orchestrator logs alongside curated LaTeX metrics
to produce per-run Markdown summaries plus a consolidated case table
for publication assets. It is designed to be callable both ad-hoc
and automatically at the end of orchestrator executions.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from utils.misc.utils_config_constants import OUTPUT_DIR
from utils.misc.utils_path import sanitize_path_component

LOGGER = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
IMG_DIR = REPO_ROOT / "publi-2026-MDPI-Netlogo-to-LUCIM" / "img"
CASE_TABLE_TEX = IMG_DIR / "compliance_per_case_table.tex"

ANALYSIS_DIR = OUTPUT_DIR / "analysis"
ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)

STAGE_ORDER = ("Operation Model", "Scenario", "Diagram")
STAGE_SHORT_LABELS = {
    "Operation Model": "OM",
    "Scenario": "SC",
    "Diagram": "DI",
}
STAGE_DIR_INFO = {
    "Operation Model": ("1_lucim_operation_model", "operation_model"),
    "Scenario": ("2_lucim_scenario", "scenario"),
    "Diagram": ("3_lucim_plantuml_diagram", "diagram"),
}
PY_AUDIT_FILE_MAP = {
    "operation_model": "output_python_operation_model.md",
    "scenario": "output_python_scenario.md",
    "diagram": "output_python_diagram.md",
}

REASONING_SHORT = {
    "minimal": "RMI",
    "low": "RLO",
    "medium": "RME",
    "high": "RHI",
}

VERBOSITY_SHORT = {
    "low": "VLO",
    "medium": "VME",
    "high": "VHI",
}

CLASS_ABBREV = {
    "TRUE POSITIVE": "TP",
    "TRUE NEGATIVE": "TN",
    "FALSE POSITIVE": "FP",
    "FALSE NEGATIVE": "FN",
    "N/A": "N/A",
}

# Mapping between deterministic Python rule identifiers and category labels
RULE_TO_CATEGORY = {
    # Valid format
    "LOM0": "Valid format",
    "LSC0": "Valid format",
    "LDR0": "Valid format",
    "JSON-FORMAT-ERROR": "Valid format",
    # Naming
    "LOM1": "Naming",
    "LOM2": "Naming",
    "LOM3": "Naming",
    "LDR27": "Naming",
    "LDR28": "Naming",
    # Cross-artifact consistency
    "LSC12": "Cross-artifact consistency",
    "LSC14": "Cross-artifact consistency",
    "LSC15": "Cross-artifact consistency",
    "LSC16": "Cross-artifact consistency",
    "LSC17": "Cross-artifact consistency",
    # Message Flow
    "LOM4": "Message Flow",
    "LOM5": "Message Flow",
    "LSC7": "Message Flow",
    "LSC8": "Message Flow",
    "LSC9": "Message Flow",
    "LSC10": "Message Flow",
    "LDR2": "Message Flow",
    "LDR3": "Message Flow",
    "LDR4": "Message Flow",
    "LDR5": "Message Flow",
    "LDR6": "Message Flow",
    "LDR7": "Message Flow",
    "LDR20": "Message Flow",
    # Temporal
    "LSC5": "Temporal",
    "LSC6": "Temporal",
    # Quantitative
    "LOM8": "Quantitative",
    "LOM9": "Quantitative",
    "LSC2": "Quantitative",
    "LSC3": "Quantitative",
    "LSC4": "Quantitative",
    "LDR1": "Quantitative",
    # Graphical Syntactic
    "LDR11": "Graphical Syntactic",
    "LDR12": "Graphical Syntactic",
    "LDR13": "Graphical Syntactic",
    "LDR14": "Graphical Syntactic",
    "LDR15": "Graphical Syntactic",
    "LDR16": "Graphical Syntactic",
    # Textual Syntactic
    "LDR17": "Textual Syntactic",
    "LDR18": "Textual Syntactic",
    "LDR19": "Textual Syntactic",
    "LDR21": "Textual Syntactic",
    "LDR22": "Textual Syntactic",
    "LDR23": "Textual Syntactic",
    "LDR24": "Textual Syntactic",
    "LDR25": "Textual Syntactic",
    "LDR26": "Textual Syntactic",
}

CATEGORY_STAGE_MAP = {
    "Valid format": "Operation Model",
    "Naming": "Diagram",
    "Cross-artifact consistency": "Scenario",
    "Message Flow": "Diagram",
    "Temporal": "Scenario",
    "Quantitative": "Operation Model",
    "Graphical Syntactic": "Diagram",
    "Textual Syntactic": "Diagram",
}


@dataclass
class StageVerdict:
    """Normalized stage verdict information extracted from orchestrator logs."""

    agent: str = "unknown"
    python: str = "unknown"
    classification: str = "N/A"

    @property
    def classification_short(self) -> str:
        return CLASS_ABBREV.get(self.classification.upper(), "N/A")


@dataclass
class RunRecord:
    """Per-run metadata and verdicts used for Markdown generation."""

    base_name: str
    timestamp: str
    model: str
    reasoning_effort: str
    reasoning_summary: str
    text_verbosity: str
    persona_set: str
    audit_mode: str
    run_dir: Path
    log_path: Path
    final_compliance: str
    stage_verdicts: Dict[str, StageVerdict]

    @property
    def reasoning_short(self) -> str:
        return REASONING_SHORT.get(self.reasoning_effort.lower(), self.reasoning_effort.upper()[:3])

    @property
    def verbosity_short(self) -> str:
        return VERBOSITY_SHORT.get(self.text_verbosity.lower(), self.text_verbosity.upper()[:3])

    @property
    def filename_stub(self) -> str:
        model_safe = sanitize_path_component(self.model)
        base_safe = sanitize_path_component(self.base_name)
        # Add audit mode suffix
        audit_mode_lower = (self.audit_mode or "classic").lower()
        audit_suffix = "llm" if audit_mode_lower == "llm" else "classic"
        return f"{self.timestamp}-{model_safe}-{base_safe}-{self.reasoning_short}-{self.verbosity_short}-{audit_suffix}"

    @property
    def markdown_path(self) -> Path:
        return ANALYSIS_DIR / f"{self.filename_stub}.md"


def _extract_rule_id(rule_id: str) -> str:
    """Return the short identifier (e.g., LSC12) extracted from a verbose rule."""
    parts = rule_id.split("-", 1)
    prefix = parts[0] if parts else rule_id
    match = re.match(r"^([A-Z]+[0-9]+)", prefix)
    return match.group(1) if match else prefix


def _get_category_for_rule(rule_id: str) -> str:
    """Map a deterministic Python rule identifier to its category."""
    if rule_id == "JSON-FORMAT-ERROR":
        return "Valid format"
    short_id = _extract_rule_id(rule_id)
    return RULE_TO_CATEGORY.get(short_id, "Unknown")


def _format_rule_counter(counter: Counter) -> str:
    """Return a readable string like `RULE (×N)` for counts."""
    if not counter:
        return "-"
    sorted_items = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    entries = []
    for rule_id, count in sorted_items:
        if count > 1:
            entries.append(f"{rule_id} (×{count})")
        else:
            entries.append(rule_id)
    return ", ".join(entries)


def _extract_python_rule_ids(md_file: Path) -> List[str]:
    """Extract rule identifiers from a Python auditor Markdown report."""
    if not md_file.exists():
        return []
    try:
        content = md_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    lines = content.splitlines()
    in_section = False
    rules: List[str] = []
    for line in lines:
        if "Non-compliant Rules" in line:
            in_section = True
            continue
        if in_section and line.startswith("##") and "Non-Compliant Rules" not in line:
            break
        if in_section:
            match = re.match(r"^\s*-\s*([A-Z0-9]+-[A-Z0-9-]+)", line)
            if match:
                rules.append(match.group(1))
            elif "- None" in line:
                break
    return rules


def _extract_violation_details_from_json(json_file: Path) -> Dict[str, List[Dict[str, Any]]]:
    """
    Extract detailed violation information from Python audit JSON output file.
    
    Returns a mapping: {short_rule_id: [violation_details, ...]}
    where each violation_detail contains: location, message, extracted_values
    """
    violations_by_rule: Dict[str, List[Dict[str, Any]]] = {}
    
    # Validate that json_file is a Path object
    if not isinstance(json_file, Path):
        return violations_by_rule
    
    if not json_file.exists():
        return violations_by_rule
    
    try:
        content = json_file.read_text(encoding="utf-8", errors="ignore")
        data = json.loads(content)
    except (OSError, json.JSONDecodeError, AttributeError):
        return violations_by_rule
    
    # Navigate to data.non_compliant_rules or data.data.non_compliant_rules
    non_compliant_rules = []
    if "data" in data:
        if isinstance(data["data"], dict):
            if "non_compliant_rules" in data["data"]:
                non_compliant_rules = data["data"]["non_compliant_rules"]
            elif "non-compliant-rules" in data["data"]:
                non_compliant_rules = data["data"]["non-compliant-rules"]
    elif "non_compliant_rules" in data:
        non_compliant_rules = data["non_compliant_rules"]
    elif "non-compliant-rules" in data:
        non_compliant_rules = data["non-compliant-rules"]
    
    if not isinstance(non_compliant_rules, list):
        return violations_by_rule
    
    for rule_entry in non_compliant_rules:
        if not isinstance(rule_entry, dict):
            continue
        rule_id = rule_entry.get("rule") or rule_entry.get("id")
        if not rule_id:
            continue
        short_id = _extract_rule_id(rule_id)
        violation_detail = {
            "location": rule_entry.get("location", ""),
            "message": rule_entry.get("msg") or rule_entry.get("message", ""),
            "extracted_values": rule_entry.get("extracted_values", {})
        }
        violations_by_rule.setdefault(short_id, []).append(violation_detail)
    
    return violations_by_rule


def _build_concrete_evidence_string(
    rule_id: str,
    violation_details: List[Dict[str, Any]],
    rule_description: Optional[str] = None
) -> str:
    """
    Build a concrete evidence string from violation details.
    
    Args:
        rule_id: Short rule ID (e.g., "LOM8")
        violation_details: List of violation detail dicts with location, message, extracted_values
        rule_description: Optional rule description to include
    
    Returns:
        A concrete evidence string explaining the violation
    """
    if not violation_details:
        return f"Rule {rule_id} is reported as non-compliant in the Python audit."
    
    # Use the first violation as primary (most violations have one instance)
    primary = violation_details[0] or {}

    # Defensive handling of location and message types (can be int, None, etc.)
    raw_location = primary.get("location", "")
    if isinstance(raw_location, (int, float)):
        location = str(raw_location)
    elif raw_location is None:
        location = ""
    else:
        location = str(raw_location)
    location = location.strip()

    raw_message = primary.get("message", "")
    if isinstance(raw_message, (int, float)):
        message = str(raw_message)
    elif raw_message is None:
        message = ""
    else:
        message = str(raw_message)
    message = message.strip()

    extracted = primary.get("extracted_values", {})
    
    # Build evidence components
    parts = []
    
    # Extract actor/event identifiers from extracted values or location
    actor_type = extracted.get("actor_type") or extracted.get("actor_name")
    event_name = extracted.get("event_name") or extracted.get("event")
    actor_content = extracted.get("actor_content")
    event_content = extracted.get("event_content")
    
    # Extract location display name
    location_display = None
    if location and location != "N/A":
        if "." in location:
            # For paths like "actors.ActMsrCreator.input_events", extract the actor name
            parts_split = location.split(".")
            if len(parts_split) >= 2:
                location_display = parts_split[1]
        else:
            location_display = location
    
    # Use actor_type from location if not in extracted values
    if not actor_type and location_display:
        actor_type = location_display
    
    # Start with rule requirement
    if rule_description:
        parts.append(f"Rule {rule_id} requires that {rule_description}")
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
                    output_names = list(output_events.keys())[:2]  # Show up to 2 examples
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
    elif message and message.strip():
        # Use message as fallback if no concrete evidence extracted
        parts.append(f"({message})")
    
    # Add location context if not already mentioned
    if location_display and location_display != actor_type:
        parts.append(f"at location `{location_display}`")
    
    # Add "in the operation model" or "in the scenario" context
    if "operation model" not in " ".join(parts).lower() and "scenario" not in " ".join(parts).lower() and "diagram" not in " ".join(parts).lower():
        if rule_id.startswith("LOM"):
            parts.append("in the operation model")
        elif rule_id.startswith("LSC"):
            parts.append("in the scenario")
        elif rule_id.startswith("LDR"):
            parts.append("in the diagram")
    
    evidence = ". ".join(parts)
    if not evidence.endswith("."):
        evidence += "."
    
    return evidence


def _parse_python_audit_details(md_file: Path, json_file: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """
    Parse a Python auditor Markdown report into per-rule details.

    Returns a mapping: {short_rule_id: {"status": "violated" or "ok", "evidence": str}}
    """
    details: Dict[str, Dict[str, Any]] = {}
    if not md_file.exists():
        return details
    try:
        content = md_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return details

    lines = content.splitlines()

    # First, collect non-compliant rules and their evidence (if any)
    non_compliant_full: List[str] = []
    non_compliant_evidence: Dict[str, List[str]] = {}
    in_nc_section = False
    current_rule: Optional[str] = None

    for line in lines:
        stripped = line.strip()

        # Detect the start of the "Non-compliant Rules" section.
        if re.match(r"^##\s+Non-?compliant Rules", stripped, flags=re.IGNORECASE):
            in_nc_section = True
            current_rule = None
            continue

        if in_nc_section:
            # End of "Non-compliant Rules" section on the next level-2 heading
            # (different from the original header) or on any level-3 heading
            # such as "### Evaluated".
            if stripped.startswith("## ") and not re.match(
                r"^##\s+Non-?compliant Rules", stripped, flags=re.IGNORECASE
            ):
                in_nc_section = False
                current_rule = None
                continue
            if stripped.startswith("### "):
                in_nc_section = False
                current_rule = None
                continue

        if not in_nc_section:
            continue

        rule_match = re.match(r"^\s*-\s*([A-Z0-9]+-[A-Z0-9-]+)", line)
        if rule_match:
            current_rule = rule_match.group(1)
            non_compliant_full.append(current_rule)
            continue

        if current_rule:
            evidence_match = re.match(r"^\s{2,}-\s*(.+)", line)
            if evidence_match:
                text = evidence_match.group(1).strip()
                if text:
                    non_compliant_evidence.setdefault(current_rule, []).append(text)

    # Second, collect fix suggestions from the dedicated section, if present.
    # These suggestions are authored at the level of the Python auditor and
    # should be surfaced in higher-level Markdown reports together with the
    # concrete evidence.
    fix_suggestions_md: Dict[str, List[str]] = {}
    in_fix_section = False
    for line in lines:
        stripped = line.strip()

        if re.match(r"^##\s+Fix Suggestions", stripped, flags=re.IGNORECASE):
            in_fix_section = True
            continue

        if in_fix_section:
            if stripped.startswith("## "):
                # End of fix suggestions section
                in_fix_section = False
                continue
            if not stripped:
                continue
            # Bullet lines like:
            # - Rule LSC6-PARAMETERS-VALUE is violated. Event `...`
            if stripped.startswith("- "):
                text = stripped[2:].strip()
                if not text:
                    continue
                rule_match = re.search(r"Rule\s+([A-Z0-9-]+)", text)
                if rule_match:
                    rule_full_id = rule_match.group(1)
                    fix_suggestions_md.setdefault(rule_full_id, []).append(text)

    # Third, collect all evaluated rules to identify non-violated ones
    evaluated_full: List[str] = []
    in_eval_section = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("### Evaluated"):
            in_eval_section = True
            continue
        if in_eval_section and stripped.startswith("### "):
            break
        if not in_eval_section:
            continue
        eval_match = re.match(r"^\s*-\s*([A-Z0-9]+-[A-Z0-9-]+)", line)
        if eval_match:
            evaluated_full.append(eval_match.group(1))

    non_compliant_short = {_extract_rule_id(rule) for rule in non_compliant_full}
    evaluated_short = {_extract_rule_id(rule) for rule in evaluated_full}

    # Extract detailed violation information from JSON if available
    json_violations = {}
    if json_file and isinstance(json_file, Path):
        try:
            if json_file.exists():
                json_violations = _extract_violation_details_from_json(json_file)
        except (AttributeError, OSError):
            # If json_file is not a valid Path or access fails, skip JSON extraction
            pass
    
    # Rule descriptions mapping (can be extended with imports if needed)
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

    # Populate violated rules with evidence and append fix suggestions when available
    for full_id in non_compliant_full:
        short_id = _extract_rule_id(full_id)
        
        # Try to get detailed violation info from JSON first
        violation_details = json_violations.get(short_id, [])
        if violation_details:
            rule_desc = rule_descriptions.get(short_id)
            evidence = _build_concrete_evidence_string(short_id, violation_details, rule_desc)
        else:
            # Fallback to markdown evidence
            evidence_lines = non_compliant_evidence.get(full_id, [])
            if evidence_lines:
                evidence = " ".join(evidence_lines)
            else:
                evidence = f"Rule {short_id} is reported as non-compliant in the Python audit."

        # Attach fix suggestions from the Python auditor markdown when present.
        # We look up suggestions using both the full rule identifier and the
        # short identifier to remain robust across formats.
        fix_texts: List[str] = []
        if full_id in fix_suggestions_md:
            fix_texts.extend(fix_suggestions_md[full_id])
        if short_id in fix_suggestions_md and short_id != full_id:
            fix_texts.extend(fix_suggestions_md[short_id])
        if fix_texts:
            # Concatenate multiple suggestions into a single readable suffix.
            joined_fixes = " ".join(fix_texts)
            evidence = f"{evidence} Fix suggestion: {joined_fixes}"
        
        details[short_id] = {
            "status": "violated",
            "evidence": evidence,
        }

    # Populate non-violated rules (evaluated but not listed as non-compliant)
    for full_id in evaluated_full:
        short_id = _extract_rule_id(full_id)
        if short_id in non_compliant_short:
            continue
        if short_id not in details:
            evidence = (
                f"Rule {short_id} was evaluated and no violation was reported in the Python audit."
            )
            details[short_id] = {
                "status": "ok",
                "evidence": evidence,
            }

    return details


def _collect_python_metrics(record: RunRecord) -> Dict[str, Any]:
    """Collect per-stage metrics for Python deterministic auditor outputs."""
    cache = RUN_ANALYSIS_CACHE.setdefault(record.run_dir, {})
    cached_metrics = cache.get("python_metrics")
    if cached_metrics is not None:
        return cached_metrics

    stage_counts = {stage: {} for stage in STAGE_ORDER}
    rule_details: Dict[str, Dict[int, Dict[str, Dict[str, Any]]]] = {
        stage: {} for stage in STAGE_ORDER
    }
    category_totals: Dict[str, Dict[str, Any]] = {}

    for stage_name, (stage_dir_name, stage_key) in STAGE_DIR_INFO.items():
        stage_path = record.run_dir / stage_dir_name
        if not stage_path.exists():
            continue
        iter_dirs: List[tuple[int, Path]] = []
        for iter_dir in stage_path.glob("iter-*"):
            if not iter_dir.is_dir():
                continue
            parts = iter_dir.name.split("-")
            if len(parts) >= 2 and parts[1].isdigit():
                iter_num = int(parts[1])
                if iter_num > 0:
                    iter_dirs.append((iter_num, iter_dir))
        iter_dirs.sort(key=lambda pair: pair[0])
        for iter_num, iter_dir in iter_dirs:
            auditor_dir = iter_dir / "2-auditor"
            if not auditor_dir.exists():
                continue
            audit_file = auditor_dir / PY_AUDIT_FILE_MAP.get(stage_key, "")
            json_file = auditor_dir / "output-data.json"
            rules = _extract_python_rule_ids(audit_file)
            details_for_iter = _parse_python_audit_details(audit_file, json_file)
            if details_for_iter:
                rule_details.setdefault(stage_name, {})[iter_num] = details_for_iter
            stage_counts.setdefault(stage_name, {})[iter_num] = len(rules)
            for rule in rules:
                category = _get_category_for_rule(rule)
                entry = category_totals.setdefault(
                    category,
                    {"total": 0, "rules": Counter(), "stage_counts": Counter()},
                )
                entry["total"] += 1
                entry["rules"][_extract_rule_id(rule)] += 1
                entry["stage_counts"][stage_name] += 1

    metrics = {
        "stage_iteration_counts": stage_counts,
        "category_totals": category_totals,
        "rule_details": rule_details,
    }
    cache["python_metrics"] = metrics
    return metrics


def _get_iteration_numbers(records: List[RunRecord]) -> List[int]:
    """Return the sorted list of iteration indices present across the provided records."""
    max_iter = 0
    for record in records:
        iter_verdicts = _extract_iteration_verdicts(record)
        for stage_iters in iter_verdicts.values():
            if stage_iters:
                max_iter = max(max_iter, max(stage_iters.keys()))
        metrics = _collect_python_metrics(record)
        for stage_counts in metrics["stage_iteration_counts"].values():
            if stage_counts:
                max_iter = max(max_iter, max(stage_counts.keys()))
    if max_iter <= 0:
        return [1]
    return list(range(1, max_iter + 1))


def _get_stage_iteration_axes(records: List[RunRecord]) -> Dict[str, List[int]]:
    """Return per-stage iteration axes, ensuring at least one column per stage."""
    axes: Dict[str, List[int]] = {}
    for stage in STAGE_ORDER:
        values = set()
        for record in records:
            iter_verdicts = _extract_iteration_verdicts(record)
            stage_iters = iter_verdicts.get(stage, {})
            values.update(stage_iters.keys())
        axes[stage] = sorted(values) if values else [1]
    return axes


RUN_ANALYSIS_CACHE: Dict[Path, Dict[str, Any]] = {}


def generate_markdown_reports_for_runs(
    run_descriptors: Iterable[Dict[str, str]],
    *,
    reset_cache: bool = False,
) -> List[Path]:
    """
    Generate Markdown reports for the provided run descriptors.

    This function only generates Markdown files. LaTeX table generation
    should be done manually using scripts/generate_tex_tables.py.

    Args:
        run_descriptors: Iterable of dictionaries containing at least
            {"run_dir": str, "log_file": str}
    """
    if reset_cache:
        RUN_ANALYSIS_CACHE.clear()
    generated_paths: List[Path] = []
    records: List[RunRecord] = []

    for descriptor in run_descriptors:
        try:
            record = _build_run_record(descriptor)
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.warning("Failed to build run record from %s: %s", descriptor, exc)
            continue
        if record is None:
            continue
        _write_markdown_report(record)
        generated_paths.append(record.markdown_path)
        records.append(record)

    # Generate consolidated orchestration summary if multiple runs.
    #
    # Historically, all runs within a session were merged into a single
    # orchestration summary file. For sessions where multiple reasoning /
    # verbosity / audit_mode combinations are launched concurrently
    # (for example RHI-VHI and RME-VME in parallel), this made it
    # impossible to obtain a per-combination summary.
    #
    # To improve this, we now split the records by
    # (reasoning_short, verbosity_short, audit_mode). When there is only
    # one such combination in the session, the legacy behaviour and file
    # naming are preserved. When there are several combinations, one
    # summary file is generated per combination, with a dedicated suffix.
    if len(records) > 1:
        # Group records by reasoning / verbosity / audit mode, regardless of model.
        combo_groups: Dict[Tuple[str, str, str], List[RunRecord]] = {}
        for record in records:
            key = (record.reasoning_short, record.verbosity_short, record.audit_mode)
            combo_groups.setdefault(key, []).append(record)

        if len(combo_groups) == 1:
            # Backward-compatible behaviour: single summary for the whole session.
            _write_orchestration_summary(records)
        else:
            # One summary per (reasoning, verbosity, audit_mode) combination.
            for key, combo_records in combo_groups.items():
                reasoning_short, verbosity_short, audit_mode = key
                _write_orchestration_summary(
                    combo_records,
                    mode_suffix=(reasoning_short, verbosity_short, audit_mode),
                )

    return generated_paths


def _build_run_record(descriptor: Dict[str, str]) -> Optional[RunRecord]:
    run_dir = Path(descriptor.get("run_dir", "")).expanduser()
    log_path = Path(descriptor.get("log_file", "")).expanduser()
    if not log_path.exists():
        # Fallback to scanning run_dir for orchestrator log
        candidate_logs = sorted(run_dir.glob("*_orchestrator.log"))
        if candidate_logs:
            log_path = candidate_logs[0]
    if not log_path.exists():
        LOGGER.warning("Orchestrator log not found for %s", run_dir)
        return None
    text = log_path.read_text(encoding="utf-8", errors="ignore")
    meta = _extract_metadata(text)
    if not meta:
        LOGGER.warning("Metadata missing in log %s", log_path)
        return None
    stage_verdicts = _extract_stage_verdicts(text)
    final_compliance = _extract_final_compliance(text)
    timestamp = _extract_timestamp_from_log_name(log_path.name)
    return RunRecord(
        base_name=meta["base"],
        timestamp=timestamp,
        model=meta["model"],
        reasoning_effort=meta["reasoning_effort"],
        reasoning_summary=meta["reasoning_summary"],
        text_verbosity=meta["text_verbosity"],
        persona_set=meta.get("persona_set", "unknown"),
        audit_mode=meta.get("audit_mode", "classic"),
        run_dir=run_dir,
        log_path=log_path,
        final_compliance=final_compliance,
        stage_verdicts=stage_verdicts,
    )


def _extract_metadata(text: str) -> Optional[Dict[str, str]]:
    param_match = re.search(
        r"Parameters:\s*model=(?P<model>[^,]+),\s*base=(?P<base>[^,]+),\s*"
        r"reasoning_effort=(?P<reff>[^,]+),\s*reasoning_summary=(?P<rsummary>[^,]+),\s*"
        r"text_verbosity=(?P<verbosity>[^\s]+)",
        text,
    )
    persona_match = re.search(r"Using persona set:\s*(?P<persona>[^\n]+)", text)
    # Use findall to get all audit mode occurrences, then take the last one
    # This handles cases where multiple runs are in the same log file
    audit_mode_matches = re.findall(
        r"\[ADK\]\s*Audit mode:\s*([a-zA-Z0-9_-]+)",
        text,
    )
    if not param_match:
        return None
    metadata = {
        "model": param_match.group("model").strip(),
        "base": param_match.group("base").strip(),
        "reasoning_effort": param_match.group("reff").strip(),
        "reasoning_summary": param_match.group("rsummary").strip(),
        "text_verbosity": param_match.group("verbosity").strip(),
    }
    if persona_match:
        metadata["persona_set"] = persona_match.group("persona").strip()
    if audit_mode_matches:
        # Take the last occurrence (most recent run)
        metadata["audit_mode"] = audit_mode_matches[-1].strip().lower()
    return metadata


def _extract_stage_verdicts(text: str) -> Dict[str, StageVerdict]:
    verdicts: Dict[str, StageVerdict] = {}
    # Pattern matches: "- Stage: agent=value, python=value — emoji CLASSIFICATION"
    # Format in log: "- Operation Model: agent=compliant, python=non-compliant — 🟥 FALSE POSITIVE"
    # Handles both compliant/non-compliant and N/A cases
    # Note: [^\u2014\n]* prevents capturing across newlines
    stage_pattern = re.compile(
        r"-\s*(Operation Model|Scenario|Diagram):\s*agent=([a-zA-Z-/]+),\s*python=([a-zA-Z-/]+)\s*\u2014\s*[^\u2014\n]*\s+(TRUE POSITIVE|TRUE NEGATIVE|FALSE POSITIVE|FALSE NEGATIVE|N/A)",
        flags=re.IGNORECASE,
    )
    for match in stage_pattern.finditer(text):
        stage = match.group(1).title()
        verdicts[stage] = StageVerdict(
            agent=match.group(2).strip(),
            python=match.group(3).strip(),
            classification=match.group(4).upper(),
        )
    # Ensure all stages exist
    for stage in STAGE_ORDER:
        verdicts.setdefault(stage, StageVerdict())
    return verdicts


def _extract_final_compliance(text: str) -> str:
    match = re.search(r"FINAL COMPLIANCE:\s*([A-Z-]+)", text)
    return match.group(1).title() if match else "Unknown"


def _extract_timestamp_from_log_name(name: str) -> str:
    match = re.search(r"_(\d{8}_\d{4})_", name)
    if match:
        return match.group(1)
    digits = re.findall(r"\d{8}_\d{4}", name)
    if digits:
        return digits[0]
    return "unknown"


def _write_markdown_report(record: RunRecord) -> None:
    lines: List[str] = []
    lines.append(f"# Run Summary - {record.base_name} ({record.timestamp})")
    lines.append("")
    lines.append("## Run Metadata")
    lines.append(f"- Model: `{record.model}`")
    lines.append(f"- Persona set: `{record.persona_set}`")
    lines.append(f"- Reasoning effort: {record.reasoning_effort} ({record.reasoning_short})")
    lines.append(f"- Reasoning summary: {record.reasoning_summary}")
    lines.append(f"- Text verbosity: {record.text_verbosity} ({record.verbosity_short})")
    run_rel = _relative_path(record.run_dir)
    lines.append(f"- Output folder: `{run_rel}`")
    lines.append(f"- Final compliance: {record.final_compliance}")
    lines.append("")

    lines.append("## Stage Verdicts (agent vs Python)")
    lines.append("| Stage | Agent verdict | Python verdict | Classification |")
    lines.append("| --- | --- | --- | --- |")
    for stage in STAGE_ORDER:
        verdict = record.stage_verdicts.get(stage, StageVerdict())
        lines.append(
            f"| {stage} | {verdict.agent} | {verdict.python} | {verdict.classification_short} |"
        )
    lines.append("")

    lines.extend(_format_stage_trends([record]))
    lines.extend(_format_python_trends([record]))
    lines.extend(_format_category_hotspots([record]))
    
    # Add compliance evolution table for this run
    lines.extend(_format_compliance_evolution_table([record]))

    # Add detailed per-rule Python audit summary for this run
    lines.extend(_format_per_rule_audit_summary([record]))

    content = "\n".join(lines).rstrip() + "\n"
    record.markdown_path.write_text(content, encoding="utf-8")
    LOGGER.info("Wrote run report: %s", record.markdown_path)


def _format_stage_trends(records: List[RunRecord]) -> List[str]:
    """Calculate TP/FN trends from actual run logs instead of LaTeX file."""
    lines: List[str] = []
    
    if not records:
        return lines
    
    # Determine model name for title
    models = {r.model for r in records}
    model_display = ", ".join(sorted(m.split("/")[-1] if "/" in m else m for m in models))
    if len(models) == 1:
        lines.append(f"## Aggregate TP/FN Trend ({model_display})")
    else:
        lines.append(f"## Aggregate TP/FN Trend (Multiple Models)")
    
    iteration_numbers = _get_iteration_numbers(records)
    # Count TP and FN per iteration for each stage
    tp_counts_by_stage: Dict[str, Dict[int, int]] = {
        stage: {iter_num: 0 for iter_num in iteration_numbers} for stage in STAGE_ORDER
    }
    fn_counts_by_stage: Dict[str, Dict[int, int]] = {
        stage: {iter_num: 0 for iter_num in iteration_numbers} for stage in STAGE_ORDER
    }
    
    # Aggregate verdicts from all records
    for record in records:
        iter_verdicts = _extract_iteration_verdicts(record)
        for stage in STAGE_ORDER:
            stage_iters = iter_verdicts.get(stage, {})
            for iter_num in iteration_numbers:
                verdict = stage_iters.get(iter_num, "N/A")
                if verdict == "TP":
                    tp_counts_by_stage[stage][iter_num] += 1
                elif verdict == "FN":
                    fn_counts_by_stage[stage][iter_num] += 1
    
    # Format output
    for stage in STAGE_ORDER:
        tp_counts = tp_counts_by_stage[stage]
        fn_counts = fn_counts_by_stage[stage]
        if any(tp_counts.values()) or any(fn_counts.values()):
            tp_str = " → ".join(str(tp_counts.get(iter_num, 0)) for iter_num in iteration_numbers)
            fn_str = " → ".join(str(fn_counts.get(iter_num, 0)) for iter_num in iteration_numbers)
            lines.append(f"- {stage}: TP {tp_str}; FN {fn_str}")
    
    lines.append("")
    lines.extend(_format_stage_iteration_table(records, iteration_numbers))
    return lines


def _format_stage_iteration_table(records: List[RunRecord], iteration_numbers: List[int]) -> List[str]:
    """Produce a Markdown table showing verdicts per iteration, per stage, per case."""
    if not records:
        return []
    lines: List[str] = []
    # Collect Python violation counts to guard against impossible FP/FN
    # combinations when Python reports zero violated rules for a given
    # stage and iteration.
    metrics = _collect_python_metrics(records[0])
    stage_counts: Dict[str, Dict[int, int]] = metrics.get("stage_iteration_counts", {})
    lines.append("### Stage verdicts by iteration")
    iter_headers = " | ".join(f"Iter {iter_num}" for iter_num in iteration_numbers)
    lines.append(f"| Case | Model | Stage | {iter_headers} |")
    lines.append("| --- | --- | --- | " + " | ".join("---" for _ in iteration_numbers) + " |")
    for record in sorted(records, key=lambda r: record_key(r)):
        iter_verdicts = _extract_iteration_verdicts(record)
        for idx, stage in enumerate(STAGE_ORDER):
            case_cell = record.base_name if idx == 0 else ""
            model_cell = record.model if idx == 0 else ""
            stage_iters = iter_verdicts.get(stage, {})
            values = []
            for iter_num in iteration_numbers:
                verdict = stage_iters.get(iter_num, "-")
                # Enforce that FP cannot appear when Python has no violated rules
                # (FP means LLM says compliant but Python says non-compliant, so Python must have violations).
                # FN is valid when Python has no violations (FN means LLM says non-compliant but Python says compliant).
                # This guards against misclassifications caused by brittle parsing of legacy auditor outputs.
                if verdict == "FP":
                    py_count = stage_counts.get(stage, {}).get(iter_num, 0)
                    if py_count == 0:
                        verdict = "N/A"
                values.append(verdict if verdict not in {"N/A", None} else "-")
            lines.append(
                "| " + " | ".join(
                    [case_cell, model_cell, stage] + values
                ) + " |"
            )
    lines.append("")
    return lines


def _format_python_trends(records: List[RunRecord]) -> List[str]:
    lines: List[str] = []
    if not records:
        return lines
    iteration_numbers = _get_iteration_numbers(records)
    aggregate_counts = {
        stage: {iter_num: 0 for iter_num in iteration_numbers} for stage in STAGE_ORDER
    }
    any_data = False
    for record in records:
        metrics = _collect_python_metrics(record)
        stage_counts = metrics["stage_iteration_counts"]
        for stage in STAGE_ORDER:
            for iter_num in iteration_numbers:
                value = stage_counts.get(stage, {}).get(iter_num, 0)
                aggregate_counts[stage][iter_num] += value
                if value:
                    any_data = True

    lines.append("## Python Auditor Violations (iteration trend)")
    if any_data:
        for stage in STAGE_ORDER:
            counts = aggregate_counts[stage]
            vio_str = " → ".join(str(counts.get(iter_num, 0)) for iter_num in iteration_numbers)
            lines.append(f"- {stage}: {vio_str}")
    else:
        lines.append("- No Python violations detected for these runs.")
    lines.append("")
    lines.extend(_format_python_iteration_table(records, iteration_numbers))
    return lines


def _format_python_iteration_table(records: List[RunRecord], iteration_numbers: List[int]) -> List[str]:
    """Produce a Markdown table for Python violations per iteration."""
    if not records:
        return []
    lines: List[str] = []
    lines.append("### Python violations by iteration and stage")
    iter_headers = " | ".join(f"Iter {iter_num}" for iter_num in iteration_numbers)
    lines.append(f"| Case | Model | Stage | {iter_headers} | Total |")
    lines.append("| --- | --- | --- | " + " | ".join("---" for _ in iteration_numbers) + " | --- |")
    for record in sorted(records, key=lambda r: record_key(r)):
        metrics = _collect_python_metrics(record)
        stage_counts = metrics["stage_iteration_counts"]
        for idx, stage in enumerate(STAGE_ORDER):
            case_cell = record.base_name if idx == 0 else ""
            model_cell = record.model if idx == 0 else ""
            iter_values = [stage_counts.get(stage, {}).get(iter_num, 0) for iter_num in iteration_numbers]
            total = sum(iter_values)
            pretty_values = [str(val) if val > 0 else "-" for val in iter_values]
            total_cell = str(total) if total > 0 else "-"
            row = [case_cell, model_cell, stage] + pretty_values + [total_cell]
            lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    return lines


def _format_per_rule_audit_summary(records: List[RunRecord]) -> List[str]:
    """
    Produce a Markdown section summarizing Python audit results per rule,
    grouped by stage and iteration, with only violated rules listed.
    """
    lines: List[str] = []
    if not records:
        return lines

    # This function is designed to be called with a single record.
    # Note: when a Python audit report only contains a "Non-compliant Rules" section
    # with "- None" and no "Evaluated" section, we cannot reconstruct the full list
    # of evaluated rules. In that situation we still emit an iteration entry with
    # "violated: None" to make the successful audit explicit.
    record = records[0]
    metrics = _collect_python_metrics(record)
    rule_details: Dict[str, Dict[int, Dict[str, Dict[str, Any]]]] = metrics.get(
        "rule_details", {}
    )
    stage_iteration_counts: Dict[str, Dict[int, int]] = metrics.get(
        "stage_iteration_counts", {}
    )

    # Check if there is any rule-level information at all
    has_any_rules = any(
        stage_map and any(iter_map for iter_map in stage_map.values())
        for stage_map in rule_details.values()
    )
    if not has_any_rules:
        return lines

    lines.append("## Per-rule audit summary by stage and iteration")
    lines.append("")

    # Build a small helper to label stages with an index
    stage_indices = {stage: idx + 1 for idx, stage in enumerate(STAGE_ORDER)}

    for stage in STAGE_ORDER:
        stage_map = rule_details.get(stage, {})
        counts_map = stage_iteration_counts.get(stage, {})

        # Union of iterations for which we have either rule-level details
        # or a recorded Python audit count (including zero-violation iterations).
        iteration_numbers = sorted(set(stage_map.keys()) | set(counts_map.keys()))
        if not iteration_numbers:
            continue

        stage_index = stage_indices.get(stage, 0)
        if stage_index > 0:
            lines.append(f"### Stage {stage_index} -- {stage}")
        else:
            lines.append(f"### {stage}")
        lines.append("")

        for iter_num in iteration_numbers:
            iter_rules = stage_map.get(iter_num, {})

            # Collect only violated rules for display. Non-violated rules remain
            # available in metrics but are intentionally omitted from the Markdown.
            violated: List[tuple[str, Dict[str, Any]]] = []
            for rule_id, payload in iter_rules.items():
                status = str(payload.get("status", "")).lower()
                if status == "violated":
                    violated.append((rule_id, payload))

            violated.sort(key=lambda pair: pair[0])

            lines.append(f"- **Iteration {iter_num}**")
            lines.append("")

            # Violated block
            lines.append("  - violated")
            if violated:
                for rule_id, payload in violated:
                    evidence = str(
                        payload.get(
                            "evidence",
                            f"Rule {rule_id} is reported as non-compliant in the Python audit.",
                        )
                    ).strip()
                    lines.append(f"    - **{rule_id} -- Violated**: {evidence}")
            else:
                lines.append("    - None")
            lines.append("")

    return lines


def _format_category_hotspots(records: List[RunRecord]) -> List[str]:
    lines: List[str] = []
    if not records:
        return lines
    category_totals = _aggregate_category_totals(records)
    if not category_totals:
        return lines
    lines.append("## Rule Category Hotspots")
    lines.append("")
    lines.append("| Category | Primary Stage | Violations | Rules |")
    lines.append("| --- | --- | --- | --- |")
    sorted_rows = sorted(
        category_totals.items(),
        key=lambda item: (-item[1]["total"], item[0]),
    )
    for category, data in sorted_rows:
        stage_counts: Counter = data["stage_counts"]
        if stage_counts:
            primary_stage = max(stage_counts.items(), key=lambda item: item[1])[0]
        else:
            primary_stage = CATEGORY_STAGE_MAP.get(category, "-")
        rules_cell = _format_rule_counter(data["rules"])
        lines.append(f"| {category} | {primary_stage} | {data['total']} | {rules_cell} |")
    lines.append("")
    return lines


def _aggregate_category_totals(records: List[RunRecord]) -> Dict[str, Dict[str, Any]]:
    """Aggregate category-level counts across multiple runs."""
    combined: Dict[str, Dict[str, Any]] = {}
    for record in records:
        metrics = _collect_python_metrics(record)
        for category, payload in metrics["category_totals"].items():
            entry = combined.setdefault(
                category,
                {"total": 0, "rules": Counter(), "stage_counts": Counter()},
            )
            entry["total"] += payload["total"]
            entry["rules"].update(payload["rules"])
            entry["stage_counts"].update(payload["stage_counts"])
    return combined


def _format_compliance_evolution_table(records: List[RunRecord]) -> List[str]:
    """
    Generate a Markdown table that mirrors the LaTeX compliance evolution layout
    but lists every model/case explicitly.
    """
    lines: List[str] = []
    if not records:
        return lines

    if len(records) == 1:
        title = f"## Compliance Evolution Table - {records[0].base_name}"
    else:
        title = "## Compliance Evolution Table - Per Case"
    lines.append(title)
    lines.append("")
    stage_axes = _get_stage_iteration_axes(records)
    column_labels: List[str] = []
    for stage in STAGE_ORDER:
        for iter_num in stage_axes[stage]:
            column_labels.append(f"{STAGE_SHORT_LABELS.get(stage, stage)} {iter_num}")
    lines.append("| Case | Model | Verdict | " + " | ".join(column_labels) + " |")
    lines.append(
        "| --- | --- | --- | " + " | ".join("---" for _ in column_labels) + " |"
    )

    verdict_rows = [
        ("TP", "TP (✓/✓)"),
        ("TN", "TN (×/×)"),
        ("FP", "FP (✓/×)"),
        ("FN", "FN (×/✓)"),
    ]

    for record in sorted(records, key=lambda r: record_key(r)):
        iter_verdicts = _extract_iteration_verdicts(record)

        # Simple internal consistency check: for each stage/iteration, any
        # FP/FN classification must align with Python metrics. If the Python
        # auditor shows zero violated rules for that stage/iteration, we
        # should not report FP/FN in the evolution table.
        metrics = _collect_python_metrics(record)
        stage_counts: Dict[str, Dict[int, int]] = metrics.get(
            "stage_iteration_counts", {}
        )

        for idx, (verdict_code, verdict_label) in enumerate(verdict_rows):
            case_cell = record.base_name if idx == 0 else ""
            model_cell = record.model if idx == 0 else ""
            row_cells = [case_cell, model_cell, verdict_label]
            for stage in STAGE_ORDER:
                stage_iters = iter_verdicts.get(stage, {})
                for iter_num in stage_axes[stage]:
                    value = stage_iters.get(iter_num, "N/A")

                    # Enforce that FP cannot appear when Python has no violated rules
                    # (FP means LLM says compliant but Python says non-compliant, so Python must have violations).
                    # FN is valid when Python has no violations (FN means LLM says non-compliant but Python says compliant).
                    # This guards against misclassifications caused by brittle parsing of legacy auditor outputs.
                    if verdict_code == "FP":
                        py_count = stage_counts.get(stage, {}).get(iter_num, 0)
                        if py_count == 0:
                            value = "N/A"

                    row_cells.append("1" if value == verdict_code else "-")
            lines.append("| " + " | ".join(row_cells) + " |")

    lines.append("")
    return lines


def _extract_python_verdict_from_md(md_path: Path) -> Optional[bool]:
    """Extract Python auditor verdict from markdown file."""
    if not md_path.exists():
        return None
    try:
        content = md_path.read_text(encoding="utf-8")

        # Primary path: rely on structured rule parsing when available.
        #
        # If the Python audit file exposes rule-level details, we can
        # classify the overall verdict deterministically:
        # - any violated rule -> non-compliant (False)
        # - only ok rules -> compliant (True)
        rule_details = _parse_python_audit_details(md_path)
        if rule_details:
            any_violated = any(
                str(payload.get("status", "")).lower() == "violated"
                for payload in rule_details.values()
            )
            return not any_violated

        # Secondary path: explicitly inspect a "## Verdict" section if present.
        # Newer auditors emit a clear high-level verdict here.
        verdict_idx = content.find("## Verdict")
        if verdict_idx != -1:
            # Read until the next level-2 heading or end of file
            tail = content[verdict_idx:]
            lines = tail.splitlines()
            verdict_lines: List[str] = []
            for line in lines[1:]:
                stripped = line.strip()
                if stripped.startswith("## "):
                    break
                if stripped.startswith("-"):
                    verdict_lines.append(stripped.lower())

            if verdict_lines:
                joined = " ".join(verdict_lines)
                # Treat any explicit mention of non-compliance or violations as False
                if "non-compliant" in joined or "violation" in joined:
                    return False
                if "compliant" in joined:
                    return True

        # Legacy fallback: keep backwards-compatible heuristics for older
        # markdown formats that do not expose structured details.
        #
        # Look for "## Compliance Status" or "## Summary" section
        if "## Compliance Status" in content or "## Summary" in content:
            # Check for compliant/non-compliant markers
            if re.search(r"\bcompliant\b", content[:1000], re.IGNORECASE):
                if "non-compliant" not in content[:1000].lower():
                    return True
                return False

        # Fallback: check for "Non-compliant Rules" section, but only
        # consider the bullets that belong to that section, not the
        # later "Evaluated" list.
        header_variants = ["## Non-compliant Rules", "## Non-Compliant Rules"]
        section_start = -1
        for header in header_variants:
            section_start = content.find(header)
            if section_start != -1:
                break
        if section_start != -1:
            section_tail = content[section_start:]
            lines = section_tail.splitlines()
            bullets: List[str] = []
            for line in lines[1:]:
                stripped = line.strip()
                if stripped.startswith("## "):
                    break
                if stripped.startswith("-"):
                    bullets.append(stripped.lower())

            # Empty list, explicit "none", or JSON-style empty list ("- []")
            # all indicate a compliant verdict.
            if not bullets:
                return True
            if all(b in ("- none", "- []") for b in bullets):
                return True

            # Any other content under "Non-compliant Rules" means there is
            # at least one violated rule.
            return False
    except Exception:
        pass
    return None


def _extract_iteration_verdicts(record: RunRecord) -> Dict[str, Dict[int, str]]:
    """Extract per-iteration verdicts for each stage from the run directory.

    The classification logic depends on the audit mode:
    - classic: only deterministic Python auditor verdicts are used
      - python=True -> TP
      - python=False -> TN
      - python=None -> N/A
    - llm: compare LLM verdict against Python verdict
      - (llm, python) pairs map to TP/TN/FP/FN as before
    """
    cache = RUN_ANALYSIS_CACHE.setdefault(record.run_dir, {})
    cached = cache.get("iteration_verdicts")
    if cached is not None:
        return cached

    verdicts_by_stage: Dict[str, Dict[int, str]] = {}
    mode = getattr(record, "audit_mode", "").lower() or "classic"
    for stage_name, (stage_dir_name, stage_key) in STAGE_DIR_INFO.items():
        stage_path = record.run_dir / stage_dir_name
        if not stage_path.exists():
            verdicts_by_stage[stage_name] = {}
            continue
        
        iter_verdicts: Dict[int, str] = {}
        # Find all iteration directories
        iter_dirs = []
        for iter_dir in stage_path.glob("iter-*"):
            if not iter_dir.is_dir():
                continue
            parts = iter_dir.name.split("-")
            if len(parts) >= 2 and parts[1].isdigit():
                iter_num = int(parts[1])
                if iter_num > 0:
                    iter_dirs.append((iter_num, iter_dir))
        
        iter_dirs.sort(key=lambda x: x[0])
        
        for iter_num, iter_dir in iter_dirs:
            auditor_dir = iter_dir / "2-auditor"
            if not auditor_dir.exists():
                continue
            
            llm_verdict: Optional[bool] = None
            python_verdict: Optional[bool] = None
            
            # Extract LLM verdict from output-data.json (only needed in llm mode)
            output_data = auditor_dir / "output-data.json"
            if mode == "llm" and output_data.exists():
                try:
                    import json
                    content = output_data.read_text(encoding="utf-8")
                    # Handle potential markdown code fences
                    if content.strip().startswith("```"):
                        lines = content.split("\n")
                        json_lines = []
                        in_json = False
                        for line in lines:
                            if line.strip().startswith("```"):
                                in_json = not in_json
                                continue
                            if in_json:
                                json_lines.append(line)
                        json_content = "\n".join(json_lines)
                    else:
                        json_content = content
                    data = json.loads(json_content)
                    # Try different possible structures
                    verdict_str = data.get("verdict") or data.get("data", {}).get("verdict")
                    if isinstance(verdict_str, str):
                        llm_verdict = verdict_str.strip().lower() == "compliant"
                    else:
                        llm_verdict = data.get("data", {}).get("is_compliant")
                except Exception:
                    pass

            # Extract Python verdict from markdown file (used in all modes)
            py_audit_file = auditor_dir / PY_AUDIT_FILE_MAP.get(stage_key, "")
            python_verdict = _extract_python_verdict_from_md(py_audit_file)

            # Classify verdict according to audit mode
            if mode == "classic":
                if python_verdict is True:
                    iter_verdicts[iter_num] = "TP"
                elif python_verdict is False:
                    iter_verdicts[iter_num] = "TN"
                else:
                    iter_verdicts[iter_num] = "N/A"
            else:
                if llm_verdict is True and python_verdict is True:
                    iter_verdicts[iter_num] = "TP"
                elif llm_verdict is True and python_verdict is False:
                    iter_verdicts[iter_num] = "FP"
                elif llm_verdict is False and python_verdict is True:
                    iter_verdicts[iter_num] = "FN"
                elif llm_verdict is False and python_verdict is False:
                    iter_verdicts[iter_num] = "TN"
                else:
                    iter_verdicts[iter_num] = "N/A"
        
        # Fallback: extract from log file if no verdicts found
        if not iter_verdicts and record.log_path.exists():
            log_text = record.log_path.read_text(encoding="utf-8", errors="ignore")
            stage_log_name = stage_name.replace(" ", " Model") if stage_name == "Operation Model" else stage_name
            pattern = re.compile(
                rf"\[AUDIT-COMPARE\]\s+{re.escape(stage_log_name)}:\s+(MATCH|MISMATCH)\s+\(agent=(True|False),\s*python=(True|False)",
                re.IGNORECASE,
            )
            matches = list(pattern.finditer(log_text))
            for idx, match in enumerate(matches, start=1):
                if idx > 3:
                    break
                agent_v = match.group(2) == "True"
                python_v = match.group(3) == "True"
                if mode == "classic":
                    if python_v:
                        iter_verdicts[idx] = "TP"
                    else:
                        iter_verdicts[idx] = "TN"
                else:
                    if agent_v and python_v:
                        iter_verdicts[idx] = "TP"
                    elif agent_v and not python_v:
                        iter_verdicts[idx] = "FP"
                    elif not agent_v and python_v:
                        iter_verdicts[idx] = "FN"
                    elif not agent_v and not python_v:
                        iter_verdicts[idx] = "TN"
        
        verdicts_by_stage[stage_name] = iter_verdicts

    cache["iteration_verdicts"] = verdicts_by_stage
    return verdicts_by_stage


def _write_case_table(records: List[RunRecord]) -> None:
    """Generate two tables: simple summary and detailed per-iteration evolution."""
    # Simple summary table (existing)
    lines: List[str] = []
    lines.append("% Auto-generated case-level compliance table")
    lines.append("\\begin{table}[H]")
    lines.append("\\caption{Case-level compliance verdicts for mistralai/codestral-2508 runs on 2025-11-25.}")
    lines.append("\\label{tab:case-level-compliance}")
    lines.append("\\centering")
    lines.append("\\small")
    lines.append("\\begin{tabular}{|l|c|c|c|}")
    lines.append("\\hline")
    lines.append("Case Study & Operation Model & Scenario & Diagram \\\\")
    lines.append("\\hline")
    for record in sorted(records, key=lambda r: record_key(r)):
        row_cells = [record.base_name]
        for stage in STAGE_ORDER:
            verdict = record.stage_verdicts.get(stage, StageVerdict())
            row_cells.append(verdict.classification_short)
        lines.append(" & ".join(row_cells) + " \\\\")
    lines.append("\\hline")
    lines.append("\\end{tabular}")
    lines.append("\\end{table}")
    CASE_TABLE_TEX.write_text("\n".join(lines) + "\n", encoding="utf-8")
    LOGGER.info("Wrote per-case compliance table: %s", CASE_TABLE_TEX)
    
    # Detailed per-iteration evolution table (new)
    evolution_lines: List[str] = []
    evolution_lines.append("% Auto-generated case-level compliance evolution by iteration")
    evolution_lines.append("% Similar to compliance_evolution_lines_bw_variant2_icons.tex but with one row per case study")
    evolution_lines.append("\\begin{table*}[!htbp]")
    evolution_lines.append("\\centering")
    evolution_lines.append("\\small")
    evolution_lines.append("\\begin{tabular}{|l|c|c|c|c|c|c|c|c|c|}")
    evolution_lines.append("\\hline")
    evolution_lines.append("\\multirow{2}{*}{Case Study} & \\multicolumn{3}{c|}{Operation Model} & \\multicolumn{3}{c|}{Scenario} & \\multicolumn{3}{c|}{Diagram} \\\\")
    evolution_lines.append("\\cline{2-10}")
    evolution_lines.append(" & Iter 1 & Iter 2 & Iter 3 & Iter 1 & Iter 2 & Iter 3 & Iter 1 & Iter 2 & Iter 3 \\\\")
    evolution_lines.append("\\hline")
    
    for record in sorted(records, key=lambda r: record_key(r)):
        iter_verdicts = _extract_iteration_verdicts(record)
        row_cells = [record.base_name]
        for stage in STAGE_ORDER:
            stage_iters = iter_verdicts.get(stage, {})
            for iter_num in [1, 2, 3]:
                verdict = stage_iters.get(iter_num, "N/A")
                row_cells.append(verdict)
        evolution_lines.append(" & ".join(row_cells) + " \\\\")
    
    evolution_lines.append("\\hline")
    evolution_lines.append("\\end{tabular}")
    evolution_lines.append("\\caption{Compliance evolution by iteration for each case study. Shows TP/TN/FP/FN verdicts per iteration (1-3) for each stage.}")
    evolution_lines.append("\\label{tab:case-compliance-evolution}")
    evolution_lines.append("\\end{table*}")
    
    evolution_table_path = IMG_DIR / "compliance_per_case_evolution_table.tex"
    evolution_table_path.write_text("\n".join(evolution_lines) + "\n", encoding="utf-8")
    LOGGER.info("Wrote per-case compliance evolution table: %s", evolution_table_path)
    
    # Generate compliance rates evolution per model (aggregated)
    _write_compliance_rates_per_model(records)
    
    # Generate compliance rates evolution per case study
    _write_compliance_rates_per_case(records)


def _count_verdicts_by_iteration(
    records: List[RunRecord], 
    group_by: str = "model"
) -> Dict[str, Dict[str, Dict[int, Dict[str, int]]]]:
    """
    Count verdicts by iteration for each group (model or case study).
    
    Returns: {group_name: {stage: {iteration: {verdict_type: count}}}}
    """
    counts: Dict[str, Dict[str, Dict[int, Dict[str, int]]]] = {}
    
    for record in records:
        group_key = record.model if group_by == "model" else record.base_name
        if group_key not in counts:
            counts[group_key] = {
                "Operation Model": {1: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                                  2: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                                  3: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}},
                "Scenario": {1: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                            2: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                            3: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}},
                "Diagram": {1: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                          2: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}, 
                          3: {"TP": 0, "TN": 0, "FP": 0, "FN": 0}},
            }
        
        iter_verdicts = _extract_iteration_verdicts(record)
        for stage in STAGE_ORDER:
            stage_iters = iter_verdicts.get(stage, {})
            for iter_num in [1, 2, 3]:
                verdict = stage_iters.get(iter_num, "N/A")
                if verdict in ["TP", "TN", "FP", "FN"]:
                    counts[group_key][stage][iter_num][verdict] += 1
    
    return counts


def _write_compliance_rates_per_model(records: List[RunRecord]) -> None:
    """Generate compliance rates evolution table per model (aggregated across case studies)."""
    counts = _count_verdicts_by_iteration(records, group_by="model")
    
    lines: List[str] = []
    lines.append("% Auto-generated compliance rates evolution per model")
    lines.append("% Evolution of compliant verdict counts across stages, iterations, and models")
    lines.append("\\begin{table*}[htbp]")
    lines.append("\\caption{Evolution of compliant verdict counts across stages, iterations, and models.}")
    lines.append("\\label{tab:compliance-rates-evolution-per-model}")
    lines.append("\\centering")
    lines.append("\\small")
    lines.append("\\begin{tabular}{||l|C{1.25cm}|C{1.25cm}||ccc||ccc||ccc||}")
    lines.append("")
    lines.append("\\hline")
    lines.append("\\multirow{3}{*}{\\parbox[c]{1.6cm}{Model}} & \\multicolumn{2}{c||}{Audit Verdicts Status} & \\multicolumn{9}{c||}{Audit Verdicts Count} \\\\")
    lines.append("\\cline{2-12}")
    lines.append(" & GenAI & Classic & \\multicolumn{3}{c||}{Operation Model} & \\multicolumn{3}{c||}{Scenario} & \\multicolumn{3}{c||}{Diagram} \\\\")
    lines.append("\\cline{4-12}")
    lines.append(" &  &  & 1st & 2nd & 3rd & 1st & 2nd & 3rd & 1st & 2nd & 3rd \\\\")
    lines.append(" \\hline")
    lines.append(" \\hline")
    
    for model in sorted(counts.keys()):
        model_short = model.replace("_", "\\_")
        model_data = counts[model]
        
        # Determine if we need multirow spanning (check if all iterations have data)
        has_iter2 = any(model_data[stage][2]["TP"] + model_data[stage][2]["TN"] + 
                       model_data[stage][2]["FP"] + model_data[stage][2]["FN"] > 0 
                       for stage in STAGE_ORDER)
        has_iter3 = any(model_data[stage][3]["TP"] + model_data[stage][3]["TN"] + 
                       model_data[stage][3]["FP"] + model_data[stage][3]["FN"] > 0 
                       for stage in STAGE_ORDER)
        
        # Build rows for each verdict type
        verdict_types = [
            ("TP", "$\\checkmark$", "$\\checkmark$"),
            ("TN", "$\\times$", "$\\times$"),
            ("FP", "$\\checkmark$", "$\\times$"),
            ("FN", "$\\times$", "$\\checkmark$"),
        ]
        
        for idx, (verdict_type, genai_sym, classic_sym) in enumerate(verdict_types):
            row_parts = []
            
            if idx == 0:
                row_parts.append(f"\\multirow{{4}}{{*}}{{{model_short}}}")
            else:
                lines.append("\\cline{2-12}")
                row_parts.append("")
            
            row_parts.append(genai_sym)
            row_parts.append(classic_sym)
            
            # Operation Model columns
            for iter_num in [1, 2, 3]:
                count = model_data["Operation Model"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Scenario columns
            for iter_num in [1, 2, 3]:
                count = model_data["Scenario"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Diagram columns
            for iter_num in [1, 2, 3]:
                count = model_data["Diagram"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Join with & and add \\
            row_str = " & ".join(row_parts) + " \\\\"
            lines.append(row_str)
        
        lines.append(" \\hline")
        lines.append(" \\hline")
    
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    
    output_path = IMG_DIR / "compliance_rates_evolution_per_model.tex"
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    LOGGER.info("Wrote compliance rates evolution per model: %s", output_path)


def _write_compliance_rates_per_case(records: List[RunRecord]) -> None:
    """Generate compliance rates evolution table per case study."""
    counts = _count_verdicts_by_iteration(records, group_by="case")
    
    lines: List[str] = []
    lines.append("% Auto-generated compliance rates evolution per case study")
    lines.append("% Evolution of compliant verdict counts across stages, iterations, and case studies")
    lines.append("\\begin{table*}[htbp]")
    lines.append("\\caption{Evolution of compliant verdict counts across stages, iterations, and case studies.}")
    lines.append("\\label{tab:compliance-rates-evolution-per-case}")
    lines.append("\\centering")
    lines.append("\\small")
    lines.append("\\begin{tabular}{||l|C{1.25cm}|C{1.25cm}||ccc||ccc||ccc||}")
    lines.append("")
    lines.append("\\hline")
    lines.append("\\multirow{3}{*}{\\parbox[c]{1.6cm}{Case Study}} & \\multicolumn{2}{c||}{Audit Verdicts Status} & \\multicolumn{9}{c||}{Audit Verdicts Count} \\\\")
    lines.append("\\cline{2-12}")
    lines.append(" & GenAI & Classic & \\multicolumn{3}{c||}{Operation Model} & \\multicolumn{3}{c||}{Scenario} & \\multicolumn{3}{c||}{Diagram} \\\\")
    lines.append("\\cline{4-12}")
    lines.append(" &  &  & 1st & 2nd & 3rd & 1st & 2nd & 3rd & 1st & 2nd & 3rd \\\\")
    lines.append(" \\hline")
    lines.append(" \\hline")
    
    for case in sorted(counts.keys()):
        case_safe = case.replace("_", "\\_").replace("-", "-")
        case_data = counts[case]
        
        # Determine if we need multirow spanning
        has_iter2 = any(case_data[stage][2]["TP"] + case_data[stage][2]["TN"] + 
                       case_data[stage][2]["FP"] + case_data[stage][2]["FN"] > 0 
                       for stage in STAGE_ORDER)
        has_iter3 = any(case_data[stage][3]["TP"] + case_data[stage][3]["TN"] + 
                       case_data[stage][3]["FP"] + case_data[stage][3]["FN"] > 0 
                       for stage in STAGE_ORDER)
        
        # Build rows for each verdict type
        verdict_types = [
            ("TP", "$\\checkmark$", "$\\checkmark$"),
            ("TN", "$\\times$", "$\\times$"),
            ("FP", "$\\checkmark$", "$\\times$"),
            ("FN", "$\\times$", "$\\checkmark$"),
        ]
        
        for idx, (verdict_type, genai_sym, classic_sym) in enumerate(verdict_types):
            row_parts = []
            
            if idx == 0:
                row_parts.append(f"\\multirow{{4}}{{*}}{{{case_safe}}}")
            else:
                lines.append("\\cline{2-12}")
                row_parts.append("")
            
            row_parts.append(genai_sym)
            row_parts.append(classic_sym)
            
            # Operation Model columns
            for iter_num in [1, 2, 3]:
                count = case_data["Operation Model"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Scenario columns
            for iter_num in [1, 2, 3]:
                count = case_data["Scenario"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Diagram columns
            for iter_num in [1, 2, 3]:
                count = case_data["Diagram"][iter_num][verdict_type]
                if count > 0:
                    row_parts.append(str(count))
                else:
                    row_parts.append("")
            
            # Join with & and add \\
            row_str = " & ".join(row_parts) + " \\\\"
            lines.append(row_str)
        
        lines.append(" \\hline")
        lines.append(" \\hline")
    
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    
    output_path = IMG_DIR / "compliance_rates_evolution_per_case.tex"
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    LOGGER.info("Wrote compliance rates evolution per case: %s", output_path)


def record_key(record: RunRecord) -> tuple:
    return (record.base_name.lower(), record.timestamp, record.model)


def _write_orchestration_summary(
    records: List[RunRecord],
    *,
    mode_suffix: Optional[Tuple[str, str, str]] = None,
) -> None:
    """Generate a consolidated Markdown summary for an orchestration session."""
    if not records:
        return
    
    # Determine session identifier from first run
    first_record = sorted(records, key=lambda r: r.timestamp)[0]
    session_timestamp = first_record.timestamp
    model_safe = sanitize_path_component(first_record.model)
    
    # Check if all runs use the same model
    models = {r.model for r in records}
    if len(models) == 1:
        # Single-model orchestration.
        #
        # When mode_suffix is None, keep legacy naming for backward
        # compatibility:
        #
        #   {timestamp}-{model}-orchestration-summary.md
        #
        # When mode_suffix is provided, append
        #   -{reasoning}-{verbosity}-{audit_mode}
        # just before the "-orchestration-summary" ending so that
        # sessions that contain several reasoning / verbosity /
        # audit_mode combinations receive one summary per combination.
        if mode_suffix is None:
            session_name = f"{session_timestamp}-{model_safe}-orchestration-summary"
        else:
            reasoning_short, verbosity_short, audit_mode = mode_suffix
            session_name = (
                f"{session_timestamp}-{model_safe}-"
                f"{reasoning_short}-{verbosity_short}-{audit_mode}-orchestration-summary"
            )
    else:
        # Multi-model orchestration: use the existing naming pattern
        # with a double hyphen.
        session_name = f"{session_timestamp}--multi-model-orchestration-summary"
    
    summary_path = ANALYSIS_DIR / f"{session_name}.md"
    
    lines: List[str] = []
    lines.append(f"# Orchestration Session Summary ({session_timestamp})")
    lines.append("")
    
    # Session metadata
    lines.append("## Session Metadata")
    lines.append(f"- Total runs: {len(records)}")
    lines.append(f"- Models: {', '.join(sorted(models))}")
    lines.append(f"- Persona set: {first_record.persona_set}")
    lines.append(f"- Date range: {min(r.timestamp for r in records)} to {max(r.timestamp for r in records)}")
    lines.append("")
    
    # Summary statistics
    total_tp = sum(1 for r in records for v in r.stage_verdicts.values() if v.classification == "TRUE POSITIVE")
    total_tn = sum(1 for r in records for v in r.stage_verdicts.values() if v.classification == "TRUE NEGATIVE")
    total_fp = sum(1 for r in records for v in r.stage_verdicts.values() if v.classification == "FALSE POSITIVE")
    total_fn = sum(1 for r in records for v in r.stage_verdicts.values() if v.classification == "FALSE NEGATIVE")
    total_na = sum(1 for r in records for v in r.stage_verdicts.values() if v.classification == "N/A")
    
    lines.append("## Overall Statistics")
    lines.append(f"- True Positives (TP): {total_tp}")
    lines.append(f"- True Negatives (TN): {total_tn}")
    lines.append(f"- False Positives (FP): {total_fp}")
    lines.append(f"- False Negatives (FN): {total_fn}")
    lines.append(f"- Not Available (N/A): {total_na}")
    lines.append("")
    
    # Compliance summary
    verified_count = sum(1 for r in records if r.final_compliance.upper() == "VERIFIED")
    non_compliant_count = sum(1 for r in records if r.final_compliance.upper() == "NON-COMPLIANT")
    unknown_count = len(records) - verified_count - non_compliant_count
    
    lines.append("## Final Compliance Summary")
    lines.append(f"- Verified: {verified_count}/{len(records)} ({verified_count*100//len(records) if records else 0}%)")
    lines.append(f"- Non-compliant: {non_compliant_count}/{len(records)} ({non_compliant_count*100//len(records) if records else 0}%)")
    if unknown_count > 0:
        lines.append(f"- Unknown: {unknown_count}/{len(records)} ({unknown_count*100//len(records)}%)")
    lines.append("")
    
    # Per-stage summary
    lines.append("## Per-Stage Summary")
    lines.append("| Stage | TP | TN | FP | FN | N/A |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for stage in STAGE_ORDER:
        stage_tp = sum(1 for r in records if r.stage_verdicts.get(stage, StageVerdict()).classification == "TRUE POSITIVE")
        stage_tn = sum(1 for r in records if r.stage_verdicts.get(stage, StageVerdict()).classification == "TRUE NEGATIVE")
        stage_fp = sum(1 for r in records if r.stage_verdicts.get(stage, StageVerdict()).classification == "FALSE POSITIVE")
        stage_fn = sum(1 for r in records if r.stage_verdicts.get(stage, StageVerdict()).classification == "FALSE NEGATIVE")
        stage_na = sum(1 for r in records if r.stage_verdicts.get(stage, StageVerdict()).classification == "N/A")
        lines.append(f"| {stage} | {stage_tp} | {stage_tn} | {stage_fp} | {stage_fn} | {stage_na} |")
    lines.append("")

    # Detailed iteration and violation tables
    lines.extend(_format_stage_trends(records))
    lines.extend(_format_python_trends(records))
    lines.extend(_format_category_hotspots(records))
    
    # Individual runs summary table
    lines.append("## Individual Runs")
    lines.append("| Case Study | Model | Reasoning | Verbosity | Final Compliance | OM | SC | DIAG |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for record in sorted(records, key=lambda r: record_key(r)):
        om_verdict = record.stage_verdicts.get("Operation Model", StageVerdict()).classification_short
        sc_verdict = record.stage_verdicts.get("Scenario", StageVerdict()).classification_short
        diag_verdict = record.stage_verdicts.get("Diagram", StageVerdict()).classification_short
        lines.append(
            f"| {record.base_name} | {record.model} | {record.reasoning_short} | {record.verbosity_short} | "
            f"{record.final_compliance} | {om_verdict} | {sc_verdict} | {diag_verdict} |"
        )
    lines.append("")
    
    # Links to individual reports
    lines.append("## Individual Run Reports")
    for record in sorted(records, key=lambda r: record_key(r)):
        rel_path = record.markdown_path.relative_to(ANALYSIS_DIR)
        lines.append(f"- [{record.base_name} ({record.timestamp})](./{rel_path})")
    lines.append("")
    
    # Add compliance evolution table for the combination
    lines.extend(_format_compliance_evolution_table(records))
    
    content = "\n".join(lines).rstrip() + "\n"
    summary_path.write_text(content, encoding="utf-8")
    LOGGER.info("Wrote orchestration session summary: %s", summary_path)


def _relative_path(path: Path) -> Path:
    try:
        return path.relative_to(REPO_ROOT)
    except ValueError:
        return path

