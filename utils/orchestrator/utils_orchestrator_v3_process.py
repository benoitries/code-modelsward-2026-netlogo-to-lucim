#!/usr/bin/env python3
"""
Orchestrator V3 Process File Utility
Handles the processing of a single NetLogo file with iterative Generator→Auditor
loops for Operation Model, Scenario, and PlantUML Diagram stages. Each stage
persists artifacts per iteration under:

- lucim_operation_model/iter-<k>/{1-generator, 2-auditor}
- lucim_scenario/iter-<k>/{1-generator, 2-auditor}
- lucim_plantuml_diagram/iter-<k>/{1-generator, 2-auditor}

The Generator plays a dual role: initial artifact generation at iteration 1, and
audit-driven corrective updates at iterations >1 using the previous artifact and
previous audit report. The workflow stops early when compliant, or proceeds to
the next stage / ends when reaching MAX_AUDIT.
"""

import json
import time
from typing import Dict, Any
from pathlib import Path

from utils.misc.utils_format import FormatUtils
from utils.orchestrator.utils_orchestrator_v3_persona_config import load_netlogo_lucim_mapping
from agent.agent_lucim_operation_auditor import audit_operation_model
from agent.agent_lucim_scenario_auditor import audit_scenario_text
from utils.misc.utils_config_constants import (
    RULES_LUCIM_OPERATION_MODEL,
    RULES_LUCIM_SCENARIO,
    DEFAULT_MAX_AUDIT,
    DEFAULT_AUDIT_MODE,
    AUDIT_MODE_OPTIONS,
)
from utils.orchestrator.utils_orchestrator_v3_persona_config import INPUT_PERSONA_DIR
from utils.audit.utils_audit_operation_model import audit_operation_model as py_audit_environment
from utils.audit.utils_audit_scenario import audit_scenario as py_audit_scenario, ALL_LSC_RULES
from utils.audit.utils_audit_diagram import audit_diagram as py_audit_diagram
from utils.audit.utils_audit_compare import compare_verdicts, log_comparison
from utils.audit.utils_audit_core import extract_audit_core
from utils.audit.utils_auditor_classic import build_rule_ids_and_fix_suggestions


def normalize_python_audit_output(py_audit_result: Dict[str, Any], stage: str) -> Dict[str, Any]:
    """
    Normalize Python auditor output to LLM-compatible format.
    
    Converts Python auditor results (which may have different structures per stage)
    to a consistent format compatible with extract_audit_core() and generator feedback.
    
    Args:
        py_audit_result: Python auditor result dict (format varies by stage)
        stage: Stage name ("operation_model", "scenario", or "diagram")
        
    Returns:
        Normalized dict with format:
        {
          "data": {
            "verdict": "compliant" | "non-compliant",
            "non-compliant-rules": [...],
            "fix_suggestions": [...],
            "coverage": {...}
          },
          "errors": None
        }
    """
    # Handle diagram stage which already returns the correct format
    if stage == "diagram":
        if isinstance(py_audit_result, dict) and "data" in py_audit_result:
            # Already in near-correct format, but ensure verdict and fix_suggestions are normalized
            data = py_audit_result.get("data", {}) or {}
            verdict = data.get("verdict", "non-compliant")
            if isinstance(verdict, bool):
                verdict = "compliant" if verdict else "non-compliant"
            elif isinstance(verdict, str):
                verdict = verdict.lower()
                if verdict not in ("compliant", "non-compliant"):
                    verdict = "compliant" if verdict in ("true", "yes", "ok") else "non-compliant"
            else:
                verdict = "non-compliant"

            # Normalize fix_suggestions: if missing or empty, derive from non-compliant-rules
            existing_fix_suggestions = data.get("fix_suggestions")
            if isinstance(existing_fix_suggestions, list) and existing_fix_suggestions:
                fix_suggestions = existing_fix_suggestions
            else:
                try:
                    violations_list = data.get("non-compliant-rules", []) or []
                    _, fix_suggestions = build_rule_ids_and_fix_suggestions(
                        violations_list,
                        rule_id_key="rule",
                        context="diagram",
                    )
                except Exception:
                    fix_suggestions = existing_fix_suggestions or []

            data["fix_suggestions"] = fix_suggestions

            return {
                "data": {
                    **data,
                    "verdict": verdict,
                },
                "errors": py_audit_result.get("errors"),
            }
    
    # Handle operation_model and scenario stages
    # These return: {"verdict": bool, "violations": [...], "fix_suggestions": [...], "rule_coverage": {...}}
    verdict = py_audit_result.get("verdict", False)
    if isinstance(verdict, bool):
        verdict_str = "compliant" if verdict else "non-compliant"
    elif isinstance(verdict, str):
        verdict_str = verdict.lower()
        if verdict_str not in ("compliant", "non-compliant"):
            verdict_str = "compliant" if verdict_str in ("true", "yes", "ok") else "non-compliant"
    else:
        verdict_str = "non-compliant"
    
    # Convert violations to non-compliant-rules format
    violations = py_audit_result.get("violations", []) or []
    non_compliant_rules = []
    for v in violations:
        if not isinstance(v, dict):
            continue
        rule_entry: Dict[str, Any] = {}
        # Map id to rule
        rule_id = v.get("id") or v.get("rule")
        if rule_id:
            rule_entry["rule"] = rule_id

        # Map message to msg
        msg = v.get("message") or v.get("msg")
        if msg:
            rule_entry["msg"] = msg

        # Map location or line
        location = v.get("location") or v.get("line")
        if location is not None:
            rule_entry["location"] = location
            rule_entry["line"] = location

        if rule_entry:
            non_compliant_rules.append(rule_entry)

    # Derive fix_suggestions in a unified way
    existing_fix_suggestions = py_audit_result.get("fix_suggestions")
    if isinstance(existing_fix_suggestions, list) and existing_fix_suggestions:
        fix_suggestions = existing_fix_suggestions
    else:
        try:
            context = "operation model" if stage == "operation_model" else "scenario"
            _, fix_suggestions = build_rule_ids_and_fix_suggestions(
                violations,
                rule_id_key="id",
                context=context,
            )
        except Exception:
            fix_suggestions = existing_fix_suggestions or []
    
    # Convert rule_coverage to coverage format
    rule_coverage = py_audit_result.get("rule_coverage", {})
    coverage = {
        "evaluated": [],
        "not_applicable": [],
        "missing_evaluation": [],
        "total_rules_in_dsl": "0"
    }
    
    # Extract evaluated rules from rule_coverage
    evaluated = []
    not_applicable = []
    missing_evaluation = []
    total_rules = 0
    
    if isinstance(rule_coverage, dict):
        for rule_id, rule_data in rule_coverage.items():
            if isinstance(rule_data, dict):
                is_compliant = rule_data.get("compliant", False)
                if is_compliant:
                    evaluated.append(rule_id)
                else:
                    # Non-compliant rules are also evaluated
                    evaluated.append(rule_id)
        total_rules = len(rule_coverage)
    
    # For scenario stage, use ALL_LSC_RULES if available to determine total
    if stage == "scenario":
        try:
            from utils.audit.utils_audit_scenario import ALL_LSC_RULES
            total_rules = len(ALL_LSC_RULES) if ALL_LSC_RULES else total_rules
        except ImportError:
            pass
    
    coverage = {
        "evaluated": sorted(evaluated),
        "not_applicable": sorted(not_applicable),
        "missing_evaluation": sorted(missing_evaluation),
        "total_rules_in_dsl": str(total_rules)
    }
    
    return {
        "data": {
            "verdict": verdict_str,
            "non-compliant-rules": non_compliant_rules,
            "fix_suggestions": fix_suggestions,
            "coverage": coverage
        },
        "errors": None
    }


async def process_netlogo_file_v3_adk(orchestrator_instance, file_info: Dict[str, Any], max_audit: int = DEFAULT_MAX_AUDIT) -> Dict[str, Any]:
    """
    Process a single NetLogo file using ADK Sequential workflow.
    
    Args:
        orchestrator_instance: Orchestrator instance
        file_info: Dictionary containing file information
        max_audit: Maximum number of audit iterations (default: DEFAULT_MAX_AUDIT)
        
    Returns:
        Dictionary containing all processing results
    """
    base_name = file_info["base_name"]
    orchestrator_instance.processed_results = {}
    
    # Determine audit mode (LLM or classic Python)
    audit_mode = getattr(orchestrator_instance, "audit_mode", None)
    if audit_mode is None:
        # Try environment variable
        import os
        audit_mode = os.getenv("AUDIT_MODE", DEFAULT_AUDIT_MODE)
    if audit_mode not in AUDIT_MODE_OPTIONS:
        orchestrator_instance.logger.warning(
            f"[ADK] Invalid audit_mode '{audit_mode}', using default '{DEFAULT_AUDIT_MODE}'"
        )
        audit_mode = DEFAULT_AUDIT_MODE
    orchestrator_instance.logger.info(f"[ADK] Audit mode: {audit_mode} (applies to all stages)")
    
    # Ensure reasoning_effort and text_verbosity are initialized (defensive check)
    if not hasattr(orchestrator_instance, "reasoning_effort"):
        orchestrator_instance.reasoning_effort = orchestrator_instance.agent_configs.get(
            "lucim_operation_model_generator", {}
        ).get("reasoning_effort", "medium")
    if not hasattr(orchestrator_instance, "text_verbosity"):
        orchestrator_instance.text_verbosity = orchestrator_instance.agent_configs.get(
            "lucim_operation_model_generator", {}
        ).get("text_verbosity", "medium")
    
    tv = orchestrator_instance.agent_configs["lucim_operation_model_generator"].get("text_verbosity", "medium")
    reff = orchestrator_instance.agent_configs["lucim_operation_model_generator"].get("reasoning_effort", "medium")
    run_dir = orchestrator_instance.fileio.create_run_directory(
        orchestrator_instance.timestamp, base_name, orchestrator_instance.model, 
        reff, tv, orchestrator_instance.selected_persona_set, version="v3-adk", audit_mode=audit_mode
    )
    orchestrator_instance.current_run_dir = run_dir
    
    total_orchestration_start_time = time.time()
    orchestrator_instance.adk_monitor.start_monitoring()
    orchestrator_instance.logger.info(f"[ADK] Starting v3 pipeline processing for {base_name} (ADK mode)...")
    
    try:
        code_content = orchestrator_instance.fileio.read_netlogo_code(file_info["code_file"])
        operation_rules_content = orchestrator_instance.fileio.load_rules_operation_model()
        scenario_rules_content = orchestrator_instance.fileio.load_rules_scenario()
        netlogo_lucim_mapping_content = load_netlogo_lucim_mapping(orchestrator_instance)
    except (FileNotFoundError, Exception) as e:
        orchestrator_instance.logger.error(f"MANDATORY INPUT MISSING: {e}")
        return {"error": f"MANDATORY INPUT MISSING: {e}", "results": {}}
    
    # Local helper to ensure a directory exists and return its Path
    def _ensure_dir(path: Path) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        return path

    # Prepare stage roots per new folder structure (prefixed with execution order)
    operation_model_root = _ensure_dir(run_dir / "1_lucim_operation_model")
    scenario_root = _ensure_dir(run_dir / "2_lucim_scenario")
    lucim_plantuml_diagram_root = _ensure_dir(run_dir / "3_lucim_plantuml_diagram")

    # Lightweight writers for per-iteration artifacts
    def _dump_json(folder: Path, filename: str, obj: Any) -> None:
        try:
            (folder / filename).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    def _dump_text(folder: Path, filename: str, text: str) -> None:
        try:
            (folder / filename).write_text(text or "", encoding="utf-8")
        except Exception:
            pass

    def _write_reasoning(folder: Path, title: str, verdict_value: Any, violations_list: Any) -> None:
        try:
            verdict_str = "compliant" if (verdict_value is True or verdict_value == "compliant") else "non-compliant"
            vlist = violations_list if isinstance(violations_list, list) else []
            lines = [
                f"# {title}",
                "",
                f"- verdict: {verdict_str}",
                f"- violations: {len(vlist)}",
            ]
            if vlist:
                lines.append("")
                lines.append("## Violations")
                for v in vlist:
                    vid = (v or {}).get("id") or "unknown"
                    msg = (v or {}).get("message") or ""
                    loc = (v or {}).get("location") or (v or {}).get("line")
                    extra = f" (at {loc})" if loc is not None else ""
                    lines.append(f"- {vid}: {msg}{extra}")
            _dump_text(folder, "output-reasoning.md", "\n".join(lines))
        except Exception:
            _dump_text(folder, "output-reasoning.md", title)

    # Iterative Step 1: Operation Model (Generator → Auditor), with per-iteration persistence
    operation_model_attempt = 0
    prev_operation_model = None
    prev_operation_audit = None
    while operation_model_attempt < max_audit:
        iter_index = operation_model_attempt + 1
        operation_model_iter_dir = _ensure_dir(operation_model_root / f"iter-{iter_index}")
        # New naming convention: subfolders under iter-<k>
        operation_model_generator_dir = _ensure_dir(operation_model_iter_dir / "1-generator")
        # 1.1 Generator (dual role: initial generation or corrective update)
        operation_model_result = orchestrator_instance.lucim_operation_model_generator_agent.generate_lucim_operation_model(
            code_content,
            netlogo_lucim_mapping_content,
            auditor_feedback=prev_operation_audit,
            previous_operation_model=prev_operation_model,
            output_dir=operation_model_generator_dir,
        )
        orchestrator_instance.processed_results["lucim_operation_model_generator"] = operation_model_result
        try:
            orchestrator_instance.lucim_operation_model_generator_agent.save_results(
                operation_model_result, base_name, orchestrator_instance.model, step_number=1, output_dir=operation_model_generator_dir
            )
        except Exception:
            pass

        operation_model_data = operation_model_result.get("data") or {}
        # 1.2 Auditor -- outputs under lucim_operation_model/iter-<k>/2-auditor
        operation_model_auditor_dir = _ensure_dir(operation_model_iter_dir / "2-auditor")
        # Read raw content from generator's output-data.json (don't assume it's valid JSON)
        operation_model_raw_content = ""
        try:
            output_data_file = operation_model_generator_dir / "output-data.json"
            if output_data_file.exists():
                operation_model_raw_content = output_data_file.read_text(encoding="utf-8")
        except Exception:
            operation_model_raw_content = ""
        
        # Audit based on selected mode (LLM or classic Python)
        if audit_mode == "llm":
            # LLM auditor (current behavior)
            # Delegate input-instructions.md writing to the auditor (includes persona + rules + OM raw content)
            operation_model_audit = audit_operation_model(
                operation_model_raw_content,
                netlogo_lucim_mapping_content,
                code_content,
                str(operation_model_auditor_dir),
                orchestrator_instance.model
            )
            operation_model_core = extract_audit_core(operation_model_audit)
            orchestrator_instance.processed_results["lucim_operation_model_auditor"] = {
                "data": operation_model_core["data"],
                "verdict": operation_model_core["verdict"],
                "non-compliant-rules": operation_model_core["non_compliant_rules"],
                "coverage": operation_model_core["coverage"],
                "errors": operation_model_core["errors"],
            }
            # Persist auditor outputs using write_all_output_files (same as generator)
            from utils.misc.utils_response_dump import write_all_output_files
            from datetime import datetime
            timestamp = datetime.now().strftime("%Y%m%d_%H%M")
            
            # Prepare results dict with all required fields for write_all_output_files
            # Full reasoning text will be extracted from raw_response in write_all_output_files
            auditor_results = {
                "reasoning_summary": operation_model_audit.get("reasoning_summary", ""),
                "data": operation_model_audit.get("data", {}),
                # Preserve None values for errors (standardized structure: None on success, list on failure)
                "errors": operation_model_audit.get("errors"),
                "tokens_used": operation_model_audit.get("tokens_used", 0),
                "input_tokens": operation_model_audit.get("input_tokens", 0),
                "total_output_tokens": operation_model_audit.get("total_output_tokens", 0),
                "reasoning_tokens": operation_model_audit.get("reasoning_tokens", 0),
                "visible_output_tokens": operation_model_audit.get("visible_output_tokens", 0),
                "raw_usage": operation_model_audit.get("raw_usage", {}),
                "raw_response": operation_model_audit.get("raw_response", {})
            }
            
            write_all_output_files(
                output_dir=operation_model_auditor_dir,
                results=auditor_results,
                agent_type="lucim_operation_model_auditor",
                base_name=base_name,
                model=orchestrator_instance.model,
                timestamp=timestamp,
                reasoning_effort=reff,
                step_number=1
            )
        else:
            # Classic Python auditor mode
            orchestrator_instance.logger.info(f"[ADK] Operation Model iteration {iter_index}: Using classic Python auditor")
        
        # Python deterministic audit (always run for comparison/reporting, but used for control in classic mode)
        # Parse operation_model_data as JSON if it's a string (new standardized format)
        # Handle standardized response structure: extract content from "data" if present
        parsed_operation_model = {}
        if isinstance(operation_model_data, dict):
            # Check if it's the standardized structure {"data": {...}, "errors": null}
            if "data" in operation_model_data and operation_model_data.get("data") is not None:
                # Extract the actual operation model from the "data" field
                parsed_operation_model = operation_model_data.get("data")
            else:
                # Direct operation model structure (no wrapping)
                parsed_operation_model = operation_model_data
        elif isinstance(operation_model_data, str) and operation_model_data.strip():
            try:
                parsed_json = json.loads(operation_model_data)
                # Check if it's the standardized structure
                if isinstance(parsed_json, dict) and "data" in parsed_json and parsed_json.get("data") is not None:
                    parsed_operation_model = parsed_json.get("data")
                else:
                    parsed_operation_model = parsed_json
            except (json.JSONDecodeError, ValueError):
                # If parsing fails, use empty dict (raw_content will still be used for LOM0 validation)
                parsed_operation_model = {}
        # Pass raw_content for LOM0-JSON-BLOCK-ONLY validation
        py_operation_model_audit = py_audit_environment(
            parsed_operation_model,
            raw_content=operation_model_raw_content
        )
        orchestrator_instance.processed_results.setdefault("python_audits", {})["operation_model"] = py_operation_model_audit
        
        # In classic mode, use Python audit as the primary audit
        if audit_mode == "classic":
            # Normalize Python audit output to LLM-compatible format
            normalized_py_audit = normalize_python_audit_output(py_operation_model_audit, "operation_model")
            operation_model_audit = normalized_py_audit
            operation_model_core = extract_audit_core(normalized_py_audit)
            orchestrator_instance.processed_results["lucim_operation_model_auditor"] = {
                "data": operation_model_core["data"],
                "verdict": operation_model_core["verdict"],
                "non-compliant-rules": operation_model_core["non_compliant_rules"],
                "coverage": operation_model_core["coverage"],
                "errors": operation_model_core["errors"],
            }
            # Write normalized audit to output-data.json for consistency
            try:
                _dump_json(operation_model_auditor_dir, "output-data.json", normalized_py_audit)
            except Exception:
                pass
        
        # Build dict for compare_verdicts (maps non-compliant-rules to violations)
        if audit_mode == "llm":
            operation_model_audit_for_compare = {
                "verdict": operation_model_audit.get("verdict"),
                "violations": operation_model_audit.get("non-compliant-rules") or []  # Map non-compliant-rules to violations for compare_verdicts
            }
        else:
            operation_model_audit_for_compare = {
                "verdict": operation_model_core.get("verdict"),
                "violations": operation_model_core.get("non_compliant_rules") or []  # Map non-compliant-rules to violations for compare_verdicts
            }
        # Compare (only meaningful in LLM mode, but run for consistency)
        if audit_mode == "llm":
            cmp_operation_model = compare_verdicts(operation_model_audit_for_compare, py_operation_model_audit)
            orchestrator_instance.processed_results.setdefault("auditor_vs_python", {})["operation_model"] = cmp_operation_model
            log_comparison(orchestrator_instance.logger, "Operation Model", cmp_operation_model)
        # Write markdown report listing non-compliant rules and a complete list of
        # evaluated rules so that downstream reporting can reconstruct both
        # violated and non-violated rules explicitly.
        try:
            operation_model_md_path = operation_model_auditor_dir / "output_python_operation_model.md"
            violations_list = (py_operation_model_audit or {}).get("violations", [])
            violated = [v.get("id") for v in violations_list if v.get("id")]
            non_compliant = sorted(list(set(violated)))
            # When available, rule_coverage exposes all rules considered by the
            # deterministic auditor, including compliant ones. This is used to
            # populate the "Evaluated" section, which in turn drives the
            # non-violated rule list in the analysis reports.
            rule_coverage = (py_operation_model_audit or {}).get("rule_coverage", {})
            if isinstance(rule_coverage, dict):
                evaluated_rules = sorted(rule_coverage.keys())
            else:
                evaluated_rules = []

            # Derive non-compliant rule ids and fix suggestions using shared helper
            non_compliant, fix_suggestions = build_rule_ids_and_fix_suggestions(
                violations_list or [],
                rule_id_key="id",
                context="operation model",
            )

            lines = [
                "# Python Audit - Operation Model",
                "",
                "## Non-compliant Rules",
            ]
            if non_compliant:
                for rid in non_compliant:
                    lines.append(f"- {rid}")
            else:
                lines.append("- None")

            lines.append("")
            lines.append("## Fix Suggestions")
            if fix_suggestions:
                for suggestion in fix_suggestions:
                    lines.append(f"- {suggestion}")
            else:
                lines.append("- []")

            # Always emit an Evaluated section so that the reporting layer can
            # derive non-violated rules directly from the Python auditor output.
            lines.append("")
            lines.append("### Evaluated")
            if evaluated_rules:
                for rid in evaluated_rules:
                    lines.append(f"- {rid}")
            else:
                # Explicit marker to indicate that no evaluated rule list was
                # available in the audit result.
                lines.append("- []")

            operation_model_md_path.write_text("\n".join(lines), encoding="utf-8")
        except Exception:
            pass
        # Decide to stop or continue
        is_compliant = operation_model_core["verdict"] == "compliant"
        if is_compliant:
            orchestrator_instance.logger.info(f"[ADK] Operation Model compliant at iteration {iter_index}; proceeding to Scenario stage.")
            break
        # Not compliant: if reached cap, proceed anyway per workflow rule
        if iter_index >= max_audit:
            orchestrator_instance.logger.warning(
                f"[ADK] Operation Model still non-compliant at cap (iteration {iter_index}); proceeding to Scenario stage as per MAX_AUDIT policy."
            )
            break
        # Prepare next iteration inputs
        prev_operation_model = operation_model_data
        prev_operation_audit = operation_model_audit
        operation_model_attempt += 1
        continue
    # end Operation Model loop

    # Validate Operation Model Generator output before proceeding to Scenario stage
    # Get the operation model from the last iteration (stored in processed_results)
    # output-data.json contains raw text (may include markdown fences), not parsed JSON
    operation_model_result = orchestrator_instance.processed_results.get("lucim_operation_model_generator", {})
    operation_model_raw_data = operation_model_result.get("data") if operation_model_result else None
    
    # Validate that operation model raw text exists (no JSON parsing - treat as raw text)
    if not operation_model_raw_data:
        orchestrator_instance.logger.error("[ADK] Operation Model Generator produced no data; cannot proceed to Scenario stage.")
        orchestrator_instance.adk_monitor.stop_monitoring()
        return {"status": "FAIL", "stage": "operation_model", "results": orchestrator_instance.processed_results}
    
    # Ensure it's a string (raw text from LLM response)
    if not isinstance(operation_model_raw_data, str):
        # Convert to string if it's not already (e.g., if it's a dict from old format)
        operation_model_raw_data = str(operation_model_raw_data)
    
    # Check that the raw text is not empty
    if not operation_model_raw_data.strip():
        orchestrator_instance.logger.error("[ADK] Operation Model data is empty; cannot proceed to Scenario stage.")
        orchestrator_instance.adk_monitor.stop_monitoring()
        return {"status": "FAIL", "stage": "operation_model", "results": orchestrator_instance.processed_results}
    
    # Pass raw text directly to Scenario Generator (no JSON parsing, no markdown extraction)
    # The Scenario Generator will use this raw text in <LUCIM-OPERATION-MODEL> tag
    operation_model_data_for_scenario = operation_model_raw_data
    
    orchestrator_instance.logger.info(f"[ADK] Operation Model raw text validated ({len(operation_model_raw_data)} chars). Proceeding to Scenario stage.")

    # Step 2: Scenario (Generator → Auditor) with iterations
    scen_attempt = 0
    prev_scenario = None
    prev_scenario_audit = None
    while scen_attempt < max_audit:
        iter_index = scen_attempt + 1
        scenario_iterator_dir = _ensure_dir(scenario_root / f"iter-{iter_index}")
        # New naming convention: subfolders under iter-<k>
        scenario_generator_dir = _ensure_dir(scenario_iterator_dir / "1-generator")
        # 2.1 Generator (dual role)
        scen_result = orchestrator_instance.lucim_scenario_generator_agent.generate_scenarios(
            operation_model_data_for_scenario,
            scenario_rules_content,
            scenario_auditor_feedback=prev_scenario_audit,
            previous_scenario=prev_scenario,
            output_dir=scenario_generator_dir
        )
        orchestrator_instance.processed_results["lucim_scenario_generator"] = scen_result
        try:
            orchestrator_instance.lucim_scenario_generator_agent.save_results(scen_result, base_name, orchestrator_instance.model, step_number=2, output_dir=scenario_generator_dir)
        except Exception:
            pass
        scen_data = scen_result.get("data")
        if scen_data is None:
            orchestrator_instance.logger.error("[ADK] Scenario synthesis produced no data.")
            orchestrator_instance.adk_monitor.stop_monitoring()
            return {"status": "FAIL", "stage": "scenario", "results": orchestrator_instance.processed_results}

        # 2.2 Auditor -- outputs under lucim_scenario/iter-<k>/2-auditor
        scenario_auditor_dir = _ensure_dir(scenario_iterator_dir / "2-auditor")
        # Write input-instructions.md with exact system_prompt (TASK + persona + DSL + scenario text)
        try:
            # Load Scenario Auditor persona from persona set
            persona_scen_path = INPUT_PERSONA_DIR / orchestrator_instance.selected_persona_set / "PSN_LUCIM_Scenario_Auditor.md"
            persona_scen_text = persona_scen_path.read_text(encoding="utf-8") if persona_scen_path.exists() else ""
        except Exception:
            persona_scen_text = ""
        
        # Read raw content from generator's output-data.json (don't assume it's valid JSON)
        scen_raw_content = ""
        try:
            output_data_file = scenario_generator_dir / "output-data.json"
            if output_data_file.exists():
                scen_raw_content = output_data_file.read_text(encoding="utf-8")
        except Exception:
            scen_raw_content = ""
        
        # Also build PlantUML text for Python fallback auditor (if needed)
        scen_text = ""
        try:
            lines: list[str] = []
            # Parse scen_data if it's a string (new standardized format: output-data.json contains raw text)
            parsed_scen_data = None
            if isinstance(scen_data, str) and scen_data.strip():
                try:
                    parsed_scen_data = json.loads(scen_data)
                except (json.JSONDecodeError, ValueError):
                    # Not valid JSON, treat as raw text
                    parsed_scen_data = None
            elif isinstance(scen_data, dict):
                parsed_scen_data = scen_data
            elif isinstance(scen_data, list):
                parsed_scen_data = scen_data
            
            # Handle standardized JSON format: { "data": { "scenario": {...} }, "errors": null }
            scenario_to_process = None
            if isinstance(parsed_scen_data, dict):
                # New standardized format: extract scenario from data.scenario
                if "data" in parsed_scen_data and isinstance(parsed_scen_data.get("data"), dict):
                    data_node = parsed_scen_data.get("data")
                    if "scenario" in data_node:
                        scenario_to_process = data_node.get("scenario")
                # Old format fallback: check if parsed_scen_data itself is a scenario dict or contains scenario key
                elif "scenario" in parsed_scen_data:
                    scenario_to_process = parsed_scen_data.get("scenario")
                # Also handle list format (old format)
                elif isinstance(parsed_scen_data, list) and len(parsed_scen_data) > 0:
                    # Old format: list of scenario objects
                    for item in parsed_scen_data:
                        if isinstance(item, dict) and "scenario" in item:
                            scenario_to_process = item.get("scenario")
                            break
            elif isinstance(parsed_scen_data, list):
                # Old format: list of scenario objects
                for item in parsed_scen_data:
                    if isinstance(item, dict) and "scenario" in item:
                        scenario_to_process = item.get("scenario")
                        break
            
            # Extract messages from scenario
            if scenario_to_process and isinstance(scenario_to_process, dict):
                msgs = scenario_to_process.get("messages", [])
                if isinstance(msgs, list):
                    for m in msgs:
                        if not isinstance(m, dict):
                            continue
                        src = m.get("source", "")
                        tgt = m.get("target", "")
                        name = m.get("event_name", m.get("name", ""))
                        params = m.get("parameters", "")
                        event_type = m.get("event_type", "")
                        # Determine arrow type based on event_type
                        # input_event: system --> actor (dashed)
                        # output_event: actor -> system (solid)
                        arrow = "-->" if event_type == "input_event" else "->"
                        # Normalize params to a simple paren suffix
                        params_str = str(params).strip()
                        if params_str and not params_str.startswith("("):
                            params_str = f"({params_str})"
                        elif not params_str:
                            params_str = "()"
                        lines.append(f"{src} {arrow} {tgt} : {name}{params_str}")
            scen_text = "\n".join(lines)
        except Exception as e:
            orchestrator_instance.logger.warning(f"[ADK] Failed to build PlantUML text from scenario: {e}")
            scen_text = ""

        # Ensure operation_model_data_for_scenario is available (mandatory parameter)
        if operation_model_data_for_scenario is None:
            orchestrator_instance.logger.error("[ADK] LUCIM operation model data is missing; cannot proceed with scenario audit.")
            orchestrator_instance.adk_monitor.stop_monitoring()
            return {"status": "FAIL", "stage": "lucim_scenario_auditor", "results": orchestrator_instance.processed_results}
        
        # Audit based on selected mode (LLM or classic Python)
        if audit_mode == "llm":
            # LLM auditor (current behavior)
            # Pass raw content from output-data.json to LLM auditor (per LSC0 rule: scenario must be JSON only)
            # Note: We pass the raw file content as-is, without assuming it's valid JSON
            scen_audit = audit_scenario_text(
                scen_raw_content,
                operation_model_data_for_scenario,
                output_dir=scenario_auditor_dir, 
                model_name=orchestrator_instance.model
            )
            try:
                # Persona + scenario raw content + rules (insert rules once)
                # Note: scen_raw_content is the raw text from output-data.json, may or may not be valid JSON
                system_prompt_scenario = f"{persona_scen_text}\n\n{scenario_rules_content}\n\n<SCENARIO-TEXT>\n{scen_raw_content}\n</SCENARIO-TEXT>"
                _dump_text(scenario_auditor_dir, "input-instructions.md", system_prompt_scenario)
            except Exception:
                pass
            scen_core = extract_audit_core(scen_audit)
            orchestrator_instance.processed_results["lucim_scenario_auditor"] = {
                "data": scen_core["data"],
                "verdict": scen_core["verdict"],
                "non-compliant-rules": scen_core["non_compliant_rules"],
                "coverage": scen_core["coverage"],
                "errors": scen_core["errors"],
            }
            # Persist auditor outputs using write_all_output_files (same as generator)
            from utils.misc.utils_response_dump import write_all_output_files
            from datetime import datetime
            timestamp = datetime.now().strftime("%Y%m%d_%H%M")
            
            # Prepare results dict with all required fields for write_all_output_files
            # Full reasoning text will be extracted from raw_response in write_all_output_files
            auditor_results = {
                "reasoning_summary": scen_audit.get("reasoning_summary", ""),
                "data": scen_audit.get("data", {}),
                # Preserve None values for errors (standardized structure: None on success, list on failure)
                "errors": scen_audit.get("errors"),
                "tokens_used": scen_audit.get("tokens_used", 0),
                "input_tokens": scen_audit.get("input_tokens", 0),
                "total_output_tokens": scen_audit.get("total_output_tokens", 0),
                "reasoning_tokens": scen_audit.get("reasoning_tokens", 0),
                "visible_output_tokens": scen_audit.get("visible_output_tokens", 0),
                "raw_usage": scen_audit.get("raw_usage", {}),
                "raw_response": scen_audit.get("raw_response", {})
            }
            
            write_all_output_files(
                output_dir=scenario_auditor_dir,
                results=auditor_results,
                agent_type="lucim_scenario_auditor",
                base_name=base_name,
                model=orchestrator_instance.model,
                timestamp=timestamp,
                reasoning_effort=reff,
                step_number=2
            )
        else:
            # Classic Python auditor mode
            orchestrator_instance.logger.info(f"[ADK] Scenario iteration {iter_index}: Using classic Python auditor")
        
        # Python deterministic audit (always run for comparison/reporting, but used for control in classic mode)
        # Pass JSON raw content first (preferred), fallback to PlantUML text
        # The audit_scenario function will automatically detect JSON vs PlantUML text
        # Pass operation model raw text for rules requiring it (LSC5, LSC6, LSC12-LSC17)
        # Validate operation model is available before calling audit
        if not operation_model_data_for_scenario:
            orchestrator_instance.logger.warning(f"[ADK] Scenario audit iteration {iter_index}: Operation model data is None or empty. Python audit may report false violations.")
        else:
            # Log operation model info for debugging (raw text, no parsing)
            text_length = len(operation_model_data_for_scenario) if isinstance(operation_model_data_for_scenario, str) else 0
            orchestrator_instance.logger.debug(f"[ADK] Scenario audit iteration {iter_index}: Using operation model raw text ({text_length} chars) for Python audit.")
        
        py_scen_audit = py_audit_scenario(
            scen_raw_content if scen_raw_content else scen_text,
            raw_content=scen_raw_content if scen_raw_content else None,
            operation_model=operation_model_data_for_scenario
        )
        orchestrator_instance.processed_results.setdefault("python_audits", {})["scenario"] = py_scen_audit
        
        # In classic mode, use Python audit as the primary audit
        if audit_mode == "classic":
            # Normalize Python audit output to LLM-compatible format
            normalized_py_audit = normalize_python_audit_output(py_scen_audit, "scenario")
            scen_audit = normalized_py_audit
            scen_core = extract_audit_core(normalized_py_audit)
            orchestrator_instance.processed_results["lucim_scenario_auditor"] = {
                "data": scen_core["data"],
                "verdict": scen_core["verdict"],
                "non-compliant-rules": scen_core["non_compliant_rules"],
                "coverage": scen_core["coverage"],
                "errors": scen_core["errors"],
            }
            # Write normalized audit to output-data.json for consistency
            try:
                _dump_json(scenario_auditor_dir, "output-data.json", normalized_py_audit)
            except Exception:
                pass
        
        # Build dict for compare_verdicts (maps non-compliant-rules to violations)
        if audit_mode == "llm":
            scen_audit_for_compare = {
                "verdict": scen_audit.get("verdict"),
                "violations": scen_audit.get("non-compliant-rules") or []  # Map non-compliant-rules to violations for compare_verdicts
            }
        else:
            scen_audit_for_compare = {
                "verdict": scen_core.get("verdict"),
                "violations": scen_core.get("non_compliant_rules") or []  # Map non-compliant-rules to violations for compare_verdicts
            }
        # Compare only in LLM auditor mode; classic mode uses Python audit as the primary source without comparison
        if audit_mode == "llm":
            cmp_scen = compare_verdicts(scen_audit_for_compare, py_scen_audit)
            orchestrator_instance.processed_results.setdefault("auditor_vs_python", {})["scenario"] = cmp_scen
            log_comparison(orchestrator_instance.logger, "Scenario", cmp_scen)
        # Write markdown report (matching JSON structure from output-data.json)
        try:
            scenario_python_md_path = scenario_auditor_dir / "output_python_scenario.md"
            py_audit = py_scen_audit or {}
            
            # Extract verdict: convert boolean to string
            verdict_bool = py_audit.get("verdict", False)
            verdict_str = "compliant" if verdict_bool else "non-compliant"
            
            # Extract non-compliant rules as full violation objects
            violations_list = py_audit.get("violations", []) or []
            if not isinstance(violations_list, list):
                violations_list = []

            # Build non-compliant rule ids and fix suggestions using shared helper
            non_compliant_rule_ids, fix_suggestions = build_rule_ids_and_fix_suggestions(
                violations_list,
                rule_id_key="id",
                context="scenario",
            )
            
            # Build coverage structure from rule_coverage
            rule_coverage = py_audit.get("rule_coverage", {})
            evaluated_rules = sorted(list(rule_coverage.keys()))
            not_applicable_rules = []  # No permissive rules for scenarios
            missing_evaluation_rules = sorted(list(ALL_LSC_RULES - set(evaluated_rules)))
            total_rules_in_dsl = str(len(ALL_LSC_RULES))
            
            # Build markdown output with rich, per-rule evidence
            lines = [
                "# Python Audit - Scenario",
                "",
                "## Verdict",
                f"- {verdict_str}",
                "",
                "## Non-compliant Rules",
            ]
            
            if non_compliant_rule_ids:
                for rule_id in non_compliant_rule_ids:
                    lines.append(f"- {rule_id}")
            elif non_compliant_rule_ids:
                # Fallback when violations list is missing but rule ids are known
                for rule_id in non_compliant_rule_ids:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")
            
            lines.extend(
                [
                    "",
                    "## Fix Suggestions",
                ]
            )
            
            if fix_suggestions:
                for suggestion in fix_suggestions:
                    lines.append(f"- {suggestion}")
            else:
                lines.append("- []")
            
            lines.extend(
                [
                    "",
                    "## Coverage",
                    "",
                    "### Evaluated",
                ]
            )
            
            if evaluated_rules:
                for rule_id in evaluated_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")
            
            lines.extend(
                [
                    "",
                    "### Not Applicable",
                ]
            )
            
            if not_applicable_rules:
                for rule_id in not_applicable_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")
            
            lines.extend(
                [
                    "",
                    "### Missing Evaluation",
                ]
            )
            
            if missing_evaluation_rules:
                for rule_id in missing_evaluation_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")
            
            lines.extend(
                [
                    "",
                    "### Total Rules in DSL",
                    f"- {total_rules_in_dsl}",
                ]
            )
            
            scenario_python_md_path.write_text("\n".join(lines), encoding="utf-8")
        except Exception as e:
            orchestrator_instance.logger.warning(f"[ADK] Failed to write Python scenario audit markdown: {e}")
            pass
        # Decision logic: Use verdict from selected audit mode (LLM or classic Python) to determine if scenario is compliant
        is_compliant_scen = scen_core["verdict"] == "compliant"
        if is_compliant_scen:
            # Log audit status for debugging
            if audit_mode == "llm" and py_scen_audit and isinstance(py_scen_audit, dict):
                py_verdict = py_scen_audit.get("verdict")
                violations = py_scen_audit.get("violations", [])
                if py_verdict is False or (isinstance(violations, list) and len(violations) > 0):
                    orchestrator_instance.logger.warning(
                        f"[ADK] Scenario iteration {iter_index}: LLM verdict is 'compliant' but Python audit detected {len(violations)} violations (FP cases). "
                        f"Proceeding to PlantUML stage per LLM verdict (Python audit not used for iteration control)."
                    )
            orchestrator_instance.logger.info(f"[ADK] Scenario compliant at iteration {iter_index} ({audit_mode} audit); proceeding to PlantUML stage.")
            break
        if iter_index >= max_audit:
            orchestrator_instance.logger.warning(
                f"[ADK] Scenario still non-compliant at cap (iteration {iter_index}); proceeding to PlantUML as per MAX_AUDIT policy."
            )
            break
        prev_scenario = scen_result.get("data")
        prev_scenario_audit = scen_audit
        scen_attempt += 1
        continue

    # Step 3: PlantUML Diagram (Generator → Auditor) with iterations
    puml_attempt = 0
    prev_puml_audit = None
    prev_puml_diagram = None
    while puml_attempt < max_audit:
        iter_index = puml_attempt + 1
        puml_iter_dir = _ensure_dir(lucim_plantuml_diagram_root / f"iter-{iter_index}")
        # New naming convention: subfolders under iter-<k>
        writer_base_dir = _ensure_dir(puml_iter_dir / "1-generator")
        # Write input-instructions.md for writer with exact system_prompt (TASK + persona + DSL + scenario data)
        try:
            persona_dir = INPUT_PERSONA_DIR / orchestrator_instance.selected_persona_set
            persona_writer_path = persona_dir / "PSN_LUCIM_PlantUML_Diagram_Generator.md"
            persona_writer_text = persona_writer_path.read_text(encoding="utf-8") if persona_writer_path.exists() else ""
            # Use raw text copy (no json.dumps or normalization)
            scen_data = orchestrator_instance.processed_results["lucim_scenario_generator"]["data"]
            if isinstance(scen_data, str):
                scen_data_text = scen_data
            else:
                scen_data_text = str(scen_data)
            diagram_rules_content = orchestrator_instance.fileio.load_rules_diagram()
            system_prompt_writer = f"{persona_writer_text}\n\n<SCENARIO-DATA>\n{scen_data_text}\n</SCENARIO-DATA>\n\n{diagram_rules_content}"
            _dump_text(writer_base_dir, "input-instructions.md", system_prompt_writer)
        except Exception:
            pass
        # 3.1 PlantUML Generator
        puml_write = orchestrator_instance.lucim_plantuml_diagram_generator_agent.generate_plantuml_diagrams(
            orchestrator_instance.processed_results["lucim_scenario_generator"]["data"],
            prev_puml_audit,
            prev_puml_diagram,
            output_dir=writer_base_dir,
        )
        orchestrator_instance.processed_results["lucim_plantuml_diagram_generator"] = puml_write
        try:
            orchestrator_instance.lucim_plantuml_diagram_generator_agent.save_results(puml_write, base_name, orchestrator_instance.model, step_number=3, output_dir=writer_base_dir)
        except Exception:
            pass

        # Extract SVG path from generator results if available
        svg_file_path = puml_write.get("svg_file")
        if svg_file_path:
            orchestrator_instance.processed_results.setdefault("lucim_plantuml_diagram_generator", {})["svg_file"] = svg_file_path

        # Resolve .puml path written by writer
        plantuml_file_path = orchestrator_instance.fileio.get_plantuml_file_path(writer_base_dir)
        if not plantuml_file_path or not orchestrator_instance.fileio.validate_plantuml_file(plantuml_file_path):
            orchestrator_instance.logger.error("[ADK] PlantUML file missing or invalid after writer. Ending workflow as FAIL.")
            orchestrator_instance.adk_monitor.stop_monitoring()
            return {"status": "FAIL", "stage": "lucim_plantuml_diagram_generator", "results": orchestrator_instance.processed_results}

        # 3.2 PlantUML Auditor -- outputs under plantuml/iter-<k>/2-auditor
        auditor_iter_dir = _ensure_dir(puml_iter_dir / "2-auditor")
        # Ensure lucim_scenario is available (mandatory parameter)
        # Get the last scenario generated from the last iteration
        # First, try to read from the last scenario generator output file to ensure we have the latest
        scenario_for_audit_raw = None
        scenario_for_audit_parsed = None
        try:
            # Find the last scenario iteration directory
            scenario_iter_dirs = sorted([d for d in scenario_root.iterdir() if d.is_dir() and d.name.startswith("iter-")], 
                                        key=lambda x: int(x.name.split("-")[1]) if x.name.split("-")[1].isdigit() else 0)
            if scenario_iter_dirs:
                last_scenario_iter_dir = scenario_iter_dirs[-1]
                last_scenario_generator_dir = last_scenario_iter_dir / "1-generator"
                output_data_file = last_scenario_generator_dir / "output-data.json"
                if output_data_file.exists():
                    scenario_for_audit_raw = output_data_file.read_text(encoding="utf-8")
                    orchestrator_instance.logger.debug(f"[ADK] Using scenario from last iteration: {last_scenario_iter_dir.name}")
        except Exception as e:
            orchestrator_instance.logger.warning(f"[ADK] Failed to read scenario from last iteration directory: {e}")
        
        # Fallback to processed_results if file reading failed
        if scenario_for_audit_raw is None:
            scenario_for_audit_raw = orchestrator_instance.processed_results.get("lucim_scenario_generator", {}).get("data")
        
        if scenario_for_audit_raw is None:
            orchestrator_instance.logger.error("[ADK] LUCIM scenario data is missing; cannot proceed with PlantUML diagram audit.")
            orchestrator_instance.adk_monitor.stop_monitoring()
            return {"status": "FAIL", "stage": "lucim_plantuml_diagram_auditor", "results": orchestrator_instance.processed_results}
        
        # Parse scenario to extract the scenario dictionary for Python auditor
        # Use the same parsing logic as in the scenario audit section
        try:
            parsed_scen_data = None
            if isinstance(scenario_for_audit_raw, str) and scenario_for_audit_raw.strip():
                try:
                    parsed_scen_data = json.loads(scenario_for_audit_raw)
                except (json.JSONDecodeError, ValueError):
                    parsed_scen_data = None
            elif isinstance(scenario_for_audit_raw, dict):
                parsed_scen_data = scenario_for_audit_raw
            elif isinstance(scenario_for_audit_raw, list):
                parsed_scen_data = scenario_for_audit_raw
            
            # Handle standardized JSON format: { "data": { "scenario": {...} }, "errors": null }
            if isinstance(parsed_scen_data, dict):
                # New standardized format: extract scenario from data.scenario
                if "data" in parsed_scen_data and isinstance(parsed_scen_data.get("data"), dict):
                    data_node = parsed_scen_data.get("data")
                    if "scenario" in data_node:
                        scenario_for_audit_parsed = data_node.get("scenario")
                    else:
                        # If no "scenario" key, use the data node itself
                        scenario_for_audit_parsed = data_node
                # Old format fallback: check if parsed_scen_data itself is a scenario dict
                elif "scenario" in parsed_scen_data:
                    scenario_for_audit_parsed = parsed_scen_data.get("scenario")
                else:
                    # Use the dict itself as scenario
                    scenario_for_audit_parsed = parsed_scen_data
            elif isinstance(parsed_scen_data, list) and len(parsed_scen_data) > 0:
                # Old format: list of scenario objects
                for item in parsed_scen_data:
                    if isinstance(item, dict):
                        if "scenario" in item:
                            scenario_for_audit_parsed = item.get("scenario")
                            break
                        else:
                            scenario_for_audit_parsed = item
                            break
        except Exception as e:
            orchestrator_instance.logger.warning(f"[ADK] Failed to parse scenario for Python auditor: {e}")
            scenario_for_audit_parsed = None
        
        # Audit based on selected mode (LLM or classic Python)
        if audit_mode == "llm":
            # LLM auditor (current behavior)
            # Pass raw scenario to LLM auditor (same as before)
            audit_res = orchestrator_instance.lucim_plantuml_diagram_auditor_agent.audit_plantuml_diagrams(
                str(plantuml_file_path),
                scenario_for_audit_raw,
                auditor_iter_dir
            )
            orchestrator_instance.processed_results["lucim_plantuml_diagram_auditor"] = audit_res
            try:
                orchestrator_instance.lucim_plantuml_diagram_auditor_agent.save_results(audit_res, base_name, orchestrator_instance.model, step_number=4, output_dir=auditor_iter_dir)
            except Exception:
                pass

            # Extract audit core (handles raw text in data field)
            # Ensure audit_res is passed correctly to extract_audit_core
            # extract_audit_core expects the full audit_res dict (with "data" field containing raw text or parsed JSON)
            # Handle None or invalid audit_res
            if audit_res is None:
                orchestrator_instance.logger.warning("[ADK] audit_res is None for PlantUML Diagram auditor")
                audit_res = {}
            # Pass to extract_audit_core for parsing (handles string or dict)
            puml_core = extract_audit_core(audit_res)
            # Defensive check: ensure puml_core is a dict
            if not isinstance(puml_core, dict):
                orchestrator_instance.logger.error(f"[ADK] extract_audit_core returned non-dict: {type(puml_core)}")
                puml_core = {
                    "data": {},
                    "verdict": "non-compliant",
                    "non_compliant_rules": [],
                    "coverage": {"total_rules_in_dsl": "0", "evaluated": [], "not_applicable": [], "missing_evaluation": []},
                    "errors": ["extract_audit_core returned non-dict"],
                }
            orchestrator_instance.processed_results["lucim_plantuml_diagram_auditor"] = {
                "data": puml_core.get("data", {}),
                "verdict": puml_core.get("verdict", "non-compliant"),
                "non-compliant-rules": puml_core.get("non_compliant_rules", []),
                "coverage": puml_core.get("coverage", {}),
                # Preserve None values for errors (standardized structure: None on success, list on failure)
                "errors": puml_core.get("errors"),
            }
        else:
            # Classic Python auditor mode
            orchestrator_instance.logger.info(f"[ADK] PlantUML Diagram iteration {iter_index}: Using classic Python auditor")
            audit_res = None
        
        # Python deterministic audit (always run for comparison/reporting, but used for control in classic mode)
        # Python deterministic audit (no-LLM) on .puml text
        # Read raw content - the auditor will automatically extract PlantUML by searching for @startuml/@enduml
        # This is robust even if the file contains JSON or corrupted JSON
        try:
            import pathlib
            puml_file_content = pathlib.Path(str(plantuml_file_path)).read_text(encoding="utf-8")
            # Pass raw content directly to auditor - it will extract PlantUML automatically
            # raw_content is used for LDR0 validation (checking for text outside PlantUML block)
            # text parameter will also be set to raw_content, and auditor extracts PlantUML from it
            puml_raw_content = puml_file_content
            puml_text = puml_file_content
            orchestrator_instance.logger.info("[ADK] Reading diagram.puml for Python audit (auditor will extract PlantUML automatically)")
        except Exception as e:
            orchestrator_instance.logger.error(f"[ADK] Failed to read PlantUML file: {e}")
            puml_text = ""
            puml_raw_content = ""
        
        # Extract SVG path from generator results if available
        svg_path = orchestrator_instance.processed_results.get("lucim_plantuml_diagram_generator", {}).get("svg_file")
        
        # Pass raw_content for LDR0-PLANTUML-BLOCK-ONLY validation
        # The auditor will automatically extract PlantUML from the text by searching for @startuml/@enduml
        # Pass svg_path for graphical rules validation (LDR11-LDR16)
        # Pass scenario for LDR17 validation (ActActorType and actorInstanceName must be valid as defined in the scenario)
        # Also pass operation_model for LDR28 validation (actor instance names must be consistent with their type definition)
        operation_model_for_audit = None
        try:
            # Get operation model from the last operation model iteration
            operation_model_iter_dirs = sorted([d for d in operation_model_root.iterdir() if d.is_dir() and d.name.startswith("iter-")], 
                                              key=lambda x: int(x.name.split("-")[1]) if x.name.split("-")[1].isdigit() else 0)
            if operation_model_iter_dirs:
                last_om_iter_dir = operation_model_iter_dirs[-1]
                last_om_generator_dir = last_om_iter_dir / "1-generator"
                om_output_data_file = last_om_generator_dir / "output-data.json"
                if om_output_data_file.exists():
                    operation_model_raw = om_output_data_file.read_text(encoding="utf-8")
                    # Parse operation model
                    try:
                        if isinstance(operation_model_raw, str) and operation_model_raw.strip():
                            parsed_om = json.loads(operation_model_raw)
                            if isinstance(parsed_om, dict):
                                if "data" in parsed_om and isinstance(parsed_om.get("data"), dict):
                                    operation_model_for_audit = parsed_om.get("data")
                                else:
                                    operation_model_for_audit = parsed_om
                    except (json.JSONDecodeError, ValueError):
                        # If parsing fails, use raw text (auditor will handle it)
                        operation_model_for_audit = operation_model_raw
        except Exception as e:
            orchestrator_instance.logger.warning(f"[ADK] Failed to read operation model for Python diagram auditor: {e}")
        
        py_puml_audit = py_audit_diagram(
            puml_text, 
            raw_content=puml_raw_content, 
            svg_path=svg_path,
            scenario=scenario_for_audit_parsed,
            operation_model=operation_model_for_audit
        )
        orchestrator_instance.processed_results.setdefault("python_audits", {})["diagram"] = py_puml_audit
        
        # In classic mode, use Python audit as the primary audit
        if audit_mode == "classic":
            # Normalize Python audit output to LLM-compatible format
            normalized_py_audit = normalize_python_audit_output(py_puml_audit, "diagram")
            audit_res = normalized_py_audit
            puml_core = extract_audit_core(normalized_py_audit)
            orchestrator_instance.processed_results["lucim_plantuml_diagram_auditor"] = {
                "data": puml_core.get("data", {}),
                "verdict": puml_core.get("verdict", "non-compliant"),
                "non-compliant-rules": puml_core.get("non_compliant_rules", []),
                "coverage": puml_core.get("coverage", {}),
                # Preserve None values for errors (standardized structure: None on success, list on failure)
                "errors": puml_core.get("errors"),
            }
            # Write normalized audit to output-data.json for consistency
            try:
                _dump_json(auditor_iter_dir, "output-data.json", normalized_py_audit)
            except Exception:
                pass
        
        # Build dict for compare_verdicts (maps non-compliant-rules to violations)
        puml_audit_for_compare = {
            "verdict": puml_core.get("verdict", "non-compliant"),
            "violations": puml_core.get("non_compliant_rules", [])  # Map non-compliant-rules to violations for compare_verdicts
        }
        # Normalize py_puml_audit for compare_verdicts (extract from data.non-compliant-rules to violations)
        py_puml_audit_for_compare = {}
        if isinstance(py_puml_audit, dict):
            audit_data = py_puml_audit.get("data", {})
            py_puml_audit_for_compare = {
                "verdict": audit_data.get("verdict"),
                "violations": audit_data.get("non-compliant-rules", [])
            }
        # Compare (only meaningful in LLM mode, but run for consistency)
        # Wrap in try/except to ensure Python audit report is always created even if comparison fails
        cmp_puml = None
        if audit_mode == "llm":
            try:
                cmp_puml = compare_verdicts(puml_audit_for_compare, py_puml_audit_for_compare)
                orchestrator_instance.processed_results.setdefault("auditor_vs_python", {})["diagram"] = cmp_puml
                log_comparison(orchestrator_instance.logger, "Diagram", cmp_puml)
                
                # Check for mismatch and log warning
                if cmp_puml and not cmp_puml.get("match", True):
                    agent_verdict = cmp_puml.get("agent_verdict")
                    python_verdict = cmp_puml.get("python_verdict")
                    agent_violations = cmp_puml.get("agent_violations_count", 0)
                    python_violations = cmp_puml.get("python_violations_count", 0)
                    
                    agent_status = "compliant" if agent_verdict else "non-compliant" if agent_verdict is False else "unknown"
                    python_status = "compliant" if python_verdict else "non-compliant" if python_verdict is False else "unknown"
                    
                    orchestrator_instance.logger.warning(
                        f"[ADK] MISMATCH detected between LLM and Python auditors for Diagram: "
                        f"LLM auditor={agent_status} ({agent_violations} violations), "
                        f"Python auditor={python_status} ({python_violations} violations). "
                        f"Workflow will proceed based on LLM auditor verdict."
                    )
            except Exception as e:
                orchestrator_instance.logger.error(f"[ADK] Failed to compare Diagram verdicts: {e}")
                import traceback
                orchestrator_instance.logger.error(f"[ADK] Traceback: {traceback.format_exc()}")
                # Create a default comparison result
                # Extract agent violations count from puml_audit_for_compare
                agent_violations_count = 0
                if isinstance(puml_audit_for_compare, dict):
                    agent_violations_list = puml_audit_for_compare.get("violations", [])
                    agent_violations_count = len(agent_violations_list) if isinstance(agent_violations_list, list) else 0
                # Extract Python violations count from py_puml_audit
                python_violations_count = 0
                if isinstance(py_puml_audit, dict):
                    audit_data = py_puml_audit.get("data", {})
                    violations_list = audit_data.get("non-compliant-rules", [])
                    python_violations_count = len(violations_list) if isinstance(violations_list, list) else 0
                cmp_puml = {
                    "match": False,
                    "agent_verdict": None,
                    "python_verdict": None,
                    "agent_violations_count": agent_violations_count,
                    "python_violations_count": python_violations_count,
                }
                orchestrator_instance.processed_results.setdefault("auditor_vs_python", {})["diagram"] = cmp_puml
        # Write markdown report (dynamic extraction, no hardcoding) including
        # both non-compliant rules and the evaluated rules coverage so that
        # analysis tools can reconstruct non-violated rules explicitly.
        try:
            diag_md_path = auditor_iter_dir / "output_python_diagram.md"
            # Ensure py_puml_audit is a dict
            if not isinstance(py_puml_audit, dict):
                orchestrator_instance.logger.warning(f"[ADK] py_puml_audit is not a dict: {type(py_puml_audit)}")
                py_puml_audit = {}
            # Read violations from the correct path: data.non-compliant-rules
            audit_data = py_puml_audit.get("data", {})
            violations_list = audit_data.get("non-compliant-rules", [])
            if not isinstance(violations_list, list):
                violations_list = []
            coverage = audit_data.get("coverage", {}) if isinstance(audit_data.get("coverage"), dict) else {}
            evaluated_rules = coverage.get("evaluated") or []
            not_applicable_rules = coverage.get("not_applicable") or []
            missing_evaluation_rules = coverage.get("missing_evaluation") or []
            total_rules_in_dsl = coverage.get("total_rules_in_dsl")

            # Extract non-compliant rule ids and fix suggestions using shared helper
            non_compliant, fix_suggestions = build_rule_ids_and_fix_suggestions(
                violations_list,
                rule_id_key="rule",
                context="diagram",
            )
            lines = [
                "# Python Audit - Diagram",
                "",
                "## Non-compliant Rules",
            ]
            if non_compliant:
                for rid in non_compliant:
                    lines.append(f"- {rid}")
            else:
                lines.append("- None")

            lines.append("")
            lines.append("## Fix Suggestions")
            if fix_suggestions:
                for suggestion in fix_suggestions:
                    lines.append(f"- {suggestion}")
            else:
                lines.append("- []")

            # Emit a coverage section mirroring the JSON structure so that the
            # reporting layer can see exactly which rules were evaluated.
            lines.append("")
            lines.append("## Coverage")
            lines.append("")
            lines.append("### Evaluated")
            if evaluated_rules:
                for rule_id in evaluated_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")

            lines.append("")
            lines.append("### Not Applicable")
            if not_applicable_rules:
                for rule_id in not_applicable_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")

            lines.append("")
            lines.append("### Missing Evaluation")
            if missing_evaluation_rules:
                for rule_id in missing_evaluation_rules:
                    lines.append(f"- {rule_id}")
            else:
                lines.append("- []")

            lines.append("")
            lines.append("### Total Rules in DSL")
            if total_rules_in_dsl is not None:
                lines.append(f"- {total_rules_in_dsl}")
            else:
                lines.append("- []")
            diag_md_path.write_text("\n".join(lines), encoding="utf-8")
            orchestrator_instance.logger.info(f"[ADK] Created Python audit report: {diag_md_path}")
        except Exception as e:
            orchestrator_instance.logger.error(f"[ADK] Failed to write Python audit report for Diagram: {e}")
            import traceback
            orchestrator_instance.logger.error(f"[ADK] Traceback: {traceback.format_exc()}")
        # Use verdict from appropriate source based on audit mode
        verdict = puml_core.get("verdict", "non-compliant")
        is_compliant_puml = verdict in ("compliant", True)
        if is_compliant_puml:
            # Check if there's a mismatch to include in the message (only in LLM mode)
            mismatch_note = ""
            if audit_mode == "llm" and cmp_puml and not cmp_puml.get("match", True):
                python_violations = cmp_puml.get("python_violations_count", 0)
                mismatch_note = f" (Note: Python auditor found {python_violations} violations - mismatch detected)"
            orchestrator_instance.logger.info(f"[ADK] PlantUML Diagram compliant at iteration {iter_index} ({audit_mode} audit){mismatch_note}; ending workflow.")
            break
        if iter_index >= max_audit:
            orchestrator_instance.logger.warning(
                f"[ADK] PlantUML Diagram still non-compliant at cap (iteration {iter_index}); ending workflow as per MAX_AUDIT policy."
            )
            break
        # Prepare next iteration: pass full audit report and previous diagram text/data
        prev_puml_audit = (audit_res or {}).get("data")
        try:
            prev_puml_diagram = plantuml_file_path.read_text(encoding="utf-8")
        except Exception:
            prev_puml_diagram = None
        puml_attempt += 1
        continue
    
    total_orchestration_time = time.time() - total_orchestration_start_time
    orchestrator_instance.execution_times["total_orchestration"] = total_orchestration_time
    
    orchestrator_instance.logger.info(f"[ADK] Workflow execution completed in {total_orchestration_time:.2f}s")
    orchestrator_instance.adk_monitor.stop_monitoring()
    
    orchestrator_instance.logger.info(f"Completed processing for {base_name}")
    orchestrator_instance.logger.info(f"Total orchestration time: {FormatUtils.format_duration(total_orchestration_time)}")
    
    orchestrator_instance.processed_results["execution_times"] = orchestrator_instance.execution_times.copy()
    orchestrator_instance.processed_results["token_usage"] = orchestrator_instance.token_usage.copy()
    orchestrator_instance.processed_results["detailed_timing"] = orchestrator_instance.detailed_timing.copy()
    
    return orchestrator_instance.processed_results

