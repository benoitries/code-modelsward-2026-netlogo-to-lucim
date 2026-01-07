#!/usr/bin/env python3
"""
Orchestrator V3 Run Utility
Handles the main run orchestration flow.
"""

from pathlib import Path
from typing import Dict, Any, Optional

from utils.misc.utils_config_constants import DEFAULT_MAX_AUDIT
from utils.misc.utils_logging import setup_orchestration_logger, format_parameter_bundle, attach_stdio_to_logger
from utils.orchestrator.utils_orchestrator_logging import OrchestratorLogger
from utils.adk.utils_adk_monitoring import get_global_monitor
from utils.orchestrator.utils_orchestrator_compliance import extract_compliance_from_results
from utils.audit.utils_audit_compare import summarize_comparisons
from utils.misc.utils_path import sanitize_path_component
from utils.openai.utils_openai_client import get_retry_stats


async def run_orchestrator_v3(orchestrator_instance, base_name: str, max_audit: int = DEFAULT_MAX_AUDIT) -> Dict[str, Any]:
    """
    Run the orchestrator for a given base name with v3 pipeline processing.
    
    Args:
        orchestrator_instance: Orchestrator instance
        base_name: Base name of the NetLogo files to process
        max_audit: Maximum number of audit iterations (default: DEFAULT_MAX_AUDIT)
        
    Returns:
        Dictionary containing all processing results
    """
    tv = orchestrator_instance.agent_configs["lucim_operation_model_generator"].get("text_verbosity", "medium")
    reff = orchestrator_instance.agent_configs["lucim_operation_model_generator"].get("reasoning_effort", "medium")
    rsum = orchestrator_instance.agent_configs["lucim_operation_model_generator"].get("reasoning_summary", "auto")
    
    audit_mode = getattr(orchestrator_instance, "audit_mode", None)
    orchestrator_instance.logger = setup_orchestration_logger(
        base_name, orchestrator_instance.model, orchestrator_instance.timestamp,
        reasoning_effort=reff, text_verbosity=tv,
        persona_set=orchestrator_instance.selected_persona_set or orchestrator_instance.persona_set,
        version="v3-adk", audit_mode=audit_mode
    )
    
    orchestrator_instance.orchestrator_logger = OrchestratorLogger(orchestrator_instance.logger)
    attach_stdio_to_logger(orchestrator_instance.logger)
    orchestrator_instance.adk_monitor = get_global_monitor(external_logger=orchestrator_instance.logger)
    
    orchestrator_instance.logger.info("[ADK] ADK monitoring initialized with orchestrator logger")
    orchestrator_instance.logger.info(f"Using persona set: {orchestrator_instance.selected_persona_set}")
    orchestrator_instance.logger.info(format_parameter_bundle(
        model=orchestrator_instance.model, base_name=base_name,
        reasoning_effort=reff, reasoning_summary=rsum, text_verbosity=tv
    ))
    orchestrator_instance.logger.info(f"Starting v3 pipeline processing for base name: {base_name} (ADK mode)")
    
    files = orchestrator_instance.fileio.find_netlogo_files(base_name)
    if not files:
        return {"error": f"No files found for base name '{base_name}'", "results": {}}
    
    results = {}
    for file_info in files:
        base_name = file_info["base_name"]
        results[base_name] = await orchestrator_instance.process_netlogo_file_v3_adk(file_info, max_audit=max_audit)
        orchestrator_instance.orchestrator_logger.log_workflow_status(base_name, results[base_name])
        orchestrator_instance.orchestrator_logger.log_error_details(results[base_name])
    
    return finalize_run_results(orchestrator_instance, base_name, files, results)


def finalize_run_results(orchestrator_instance, base_name: str, files: list, results: Dict[str, Any]) -> Dict[str, Any]:
    """Finalize and log run results summary."""
    orchestrator_instance.logger.info(f"Completed processing for {base_name}")
    orchestrator_instance.logger.info(f"\n{'='*60}\nORCHESTRATION SUMMARY FOR: {base_name}\n{'='*60}")
    
    final_result = results.get(base_name, {})
    # Some failure paths wrap actual step outputs under "results".
    # Use the inner dict for logging when present so audits are not N/A.
    effective_results = final_result.get("results", final_result) if isinstance(final_result, dict) else {}
    orchestrator_instance.orchestrator_logger.log_execution_timing(orchestrator_instance.execution_times)
    orchestrator_instance.orchestrator_logger.log_detailed_agent_status(effective_results)
    orchestrator_instance.orchestrator_logger.log_audit_analysis(effective_results)
    orchestrator_instance.orchestrator_logger.log_output_files(
        base_name, orchestrator_instance.timestamp, orchestrator_instance.model, effective_results
    )
    
    successful_agents = sum(
        1
        for key, value in effective_results.items()
        if isinstance(value, dict) and value.get("data") is not None
    )
    total_agents = len(
        [
            k
            for k in effective_results.keys()
            if k not in ["execution_times", "token_usage", "detailed_timing"]
        ]
    )
    
    final_compliance = extract_compliance_from_results(effective_results)
    orchestrator_instance.orchestrator_logger.log_pipeline_completion(successful_agents, total_agents, final_compliance)
    orchestrator_instance.orchestrator_logger.log_compliance_status(final_compliance)

    # Harmonize ADK monitoring metrics with orchestrator pipeline summary.
    adk_monitor = getattr(orchestrator_instance, "adk_monitor", None)
    if adk_monitor is not None:
        try:
            adk_summary = adk_monitor.get_metrics_summary()
            total_executed = adk_summary.get("total_agents_executed", 0)
            # Only inject fallback totals when the monitor did not record any executions
            # but the orchestrator has reliable pipeline level counts.
            if total_executed == 0 and total_agents > 0:
                failed_agents = max(0, total_agents - successful_agents)
                total_retries = adk_summary.get("total_retries", 0)
                adk_monitor.set_fallback_totals(
                    total_agents_executed=total_agents,
                    successful_executions=successful_agents,
                    failed_executions=failed_agents,
                    total_retries=total_retries,
                )
                adk_summary = adk_monitor.get_metrics_summary()

            # Persist ADK metrics in effective results for downstream analysis.
            effective_results["adk_metrics"] = adk_summary

            orchestrator_instance.logger.info("[ADK] Generating ADK monitoring summary...")
            adk_monitor.log_summary()
            orchestrator_instance.logger.info(
                "[ADK] ADK metrics summary: "
                f"{adk_summary.get('total_agents_executed', 0)} agents executed, "
                f"{adk_summary.get('successful_executions', 0)} successful, "
                f"{adk_summary.get('failed_executions', 0)} failed, "
                f"{adk_summary.get('total_retries', 0)} retries"
            )
        except Exception:
            orchestrator_instance.logger.warning(
                "[ADK] Failed to compute ADK metrics summary from monitor",
                exc_info=True,
            )

    # Auditor metrics (step 6 vs step 8)
    initial_audit = effective_results.get("lucim_plantuml_diagram_auditor") or {}
    final_audit = {}
    if isinstance(initial_audit, dict) and isinstance(final_audit, dict) and initial_audit and final_audit:
        orchestrator_instance.orchestrator_logger.log_auditor_metrics(initial_audit, final_audit)

    orchestrator_instance.logger.info(f"{'='*60}")

    # SUMMARY: auditor vs python unit-test-like deterministic auditors
    comparisons = (final_result or {}).get("auditor_vs_python") or {}
    if comparisons:
        agg = summarize_comparisons(comparisons)
        orchestrator_instance.logger.info("[AUDIT-COMPARE] Summary (agent auditors vs deterministic Python):")
        orchestrator_instance.logger.info(
            f"[AUDIT-COMPARE] Matches: {agg.get('matches',0)}/{agg.get('total',0)} | Mismatches: {agg.get('mismatches',0)}"
        )
        for stage, cmpres in comparisons.items():
            status = "MATCH" if cmpres.get('match') else "MISMATCH"
            orchestrator_instance.logger.info(
                f"[AUDIT-COMPARE] {stage}: {status} (agent={cmpres.get('agent_verdict')}, python={cmpres.get('python_verdict')})"
            )
    
    # Log retry summary per agent and per macro-stage based on OpenAI/OpenRouter client stats
    try:
        retry_stats = get_retry_stats()
        if retry_stats:
            orchestrator_instance.logger.info("[RETRY-SUMMARY][AGENT] Detailed retry counts per agent:")
            for agent_name, count in sorted(retry_stats.items()):
                orchestrator_instance.logger.info(
                    "[RETRY-SUMMARY][AGENT] %s: %d retries",
                    agent_name,
                    count,
                )
            op_retries = retry_stats.get("operation_model_generator", 0) + retry_stats.get("operation_model_auditor", 0)
            scen_retries = retry_stats.get("scenario_generator", 0) + retry_stats.get("scenario_auditor", 0)
            puml_retries = retry_stats.get("plantuml_generator", 0) + retry_stats.get("plantuml_auditor", 0)
            total_retries = sum(retry_stats.values())
            orchestrator_instance.logger.info(
                "[RETRY-SUMMARY][STAGES] Operation Model: %d, Scenario: %d, PlantUML: %d, Total: %d",
                op_retries,
                scen_retries,
                puml_retries,
                total_retries,
            )
    except Exception:
        orchestrator_instance.logger.warning(
            "[RETRY-SUMMARY] Failed to compute retry summary from client-level stats",
            exc_info=True,
        )

    current_run_dir = getattr(orchestrator_instance, "current_run_dir", None)
    run_dir_path: Optional[Path]
    if current_run_dir:
        run_dir_path = Path(current_run_dir)
    else:
        run_dir_path = None
    log_file_path = None
    if run_dir_path:
        model_safe = sanitize_path_component(orchestrator_instance.model)
        log_file_path = run_dir_path / f"{base_name}_{orchestrator_instance.timestamp}_{model_safe}_orchestrator.log"

    return {
        "base_name": base_name,
        "files_processed": len(files),
        "total_agents": total_agents,
        "successful_agents": successful_agents,
        "failed_agents": total_agents - successful_agents,
        "success_rate": (successful_agents/total_agents)*100 if total_agents > 0 else 0,
        "results": results,
        "final_compliance": final_compliance,
        "run_directory": str(run_dir_path) if run_dir_path else None,
        "log_file": str(log_file_path) if log_file_path else None,
    }

