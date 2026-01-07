# NetLogo to LUCIM Agentic Workflow

A multi-agent orchestration system that converts NetLogo models to LUCIM (Language for Unified Communication and Interaction Modeling) representations using Google ADK (Agent Development Kit).

## Overview

This project implements a 6-agent pipeline that:
1. Generates LUCIM Operation Models from NetLogo source code
2. Generates LUCIM Scenarios from Operation Models
3. Generates PlantUML diagrams from Scenarios
4. Audits each stage for compliance with LUCIM rules

The orchestrator uses Google ADK for agent coordination and supports multiple LLM providers (OpenAI, Gemini, OpenRouter).

## Requirements

- Python 3.11 or higher
- Google ADK >= 1.12.0
- API keys for at least one LLM provider (OpenAI, Gemini, or OpenRouter)

## Installation

### Using uv (recommended)

```bash
uv sync
```

### Using pip

```bash
pip install -e .
```

Or install dependencies directly:

```bash
pip install -r requirements.txt
```

## Configuration

Create a `.env` file in the project root with your API keys:

```bash
# For OpenAI models (gpt-5, gpt-4, etc.)
OPENAI_API_KEY=your-openai-api-key

# For Gemini models
GEMINI_API_KEY=your-gemini-api-key

# For OpenRouter models (Mistral, Llama, etc.)
OPENROUTER_API_KEY=your-openrouter-api-key
```

### AI Models Configuration

The available AI models are defined in `utils_config_constants.py` in the `AVAILABLE_MODELS` list. This is the single source of truth for model selection.

To add or modify available models, edit the `AVAILABLE_MODELS` list in `utils_config_constants.py`:

```python
AVAILABLE_MODELS = [
  "gpt-5-nano-2025-08-07",      # OpenAI models
  "gpt-5-mini-2025-08-07",
  "gpt-5-2025-08-07",
  "gemini-2.5-flash",            # Google Gemini models
  "gemini-2.5-pro",
  "mistralai/devstral-2512:free", # OpenRouter models
  "qwen/qwen3-235b-a22b-thinking-2507",
  "meta-llama/llama-4-maverick",
]
```

**Model naming conventions:**
- OpenAI models: Use the exact model identifier (e.g., `gpt-5-nano-2025-08-07`)
- Gemini models: Use the model name (e.g., `gemini-2.5-flash`)
- OpenRouter models: Use the full path format `provider/model-name` (e.g., `mistralai/devstral-2512:free`)

The default model is automatically set to the first model in the list (`AVAILABLE_MODELS[0]`). The orchestrator will automatically select the appropriate API key based on the chosen model.

## Usage

Run the orchestrator:

```bash
uv run python main_orchestrator.py
```

The orchestrator will:
1. Display available NetLogo models from `input-netlogo/`
2. Let you select models and LLM configurations
3. Process the selected models through the pipeline
4. Generate outputs in `output/runs/`

## Input Directory Structure

The project expects the following input directories:

- `input-netlogo/` - NetLogo source files (`*-netlogo-code.md`) and interface images (`*-netlogo-interface-*.png`)
- `input-persona/` - Agent personas and rules (especially `persona-v3-limited-agents/`)
- `input-valid-examples/` - Valid example diagrams for reference
- `input-task/` - Task definitions (optional)
- `input-images/` - Supporting images (optional)

## Output Structure

Outputs are generated under `output/runs/<YYYY-MM-DD>/<HHMM>-<PERSONA_SET>/` with:
- Per-combination folders: `<case>-<model-name>-reason-<reasoning-value>-verb-<verbosity-value>/`
- Per-stage folders: `1_lucim_operation_model/iter-<k>/`, `2_lucim_scenario/iter-<k>/`, `3_lucim_plantuml_diagram/iter-<k>/`
- Artifacts: `output-response.json`, `output-reasoning.md`, `output-data.json`, `diagram.puml`

## Project Structure

- `main_orchestrator.py` - Main entry point (orchestrator class)
- `utils_orchestrator_v3_*.py` - Orchestrator utilities
- `agent_lucim_*.py` - Agent implementations (generators and auditors)
- `utils_*.py` - Utility modules (config, API clients, audit, etc.)
- `input-*/` - Input directories

## License
Creative Commons Attribution-NonCommercial 4.0 International (CC BY-NC 4.0)
You are free to:

- Share — copy and redistribute the material in any medium or format.
- Adapt — remix, transform, and build upon the material.

Under the following terms:

- Attribution — You must give appropriate credit, provide a link to the license, and indicate if changes were made. You may do so in any reasonable manner, but not in any way that suggests the licensor endorses you or your use.
- NonCommercial — You may not use the material for commercial purposes.

No additional restrictions — You may not apply legal terms or technological measures that legally restrict others from doing anything the license permits.

Official license text: https://creativecommons.org/licenses/by-nc/4.0/legalcode

## Citation

If you use this project in your research, please cite the related peer-reviewed paper:
Benoit Ries, Nicolas Guelfi, Tiago Sousa, "Towards Model Compliance using Generative Agents: A NetLogo to Sequence Diagrams Experiment", Proceedings of the 14th International Conference on Model-Based Software and Systems Engineering (MODELSWARD 2026), Marbella, Spain, March 2026.

```bibtex
@inproceedings{ries2026towards,
  title={Towards Model Compliance using Generative Agents: A NetLogo to Sequence Diagrams Experiment},
  author={Ries, Benoit and Guelfi, Nicolas and Sousa, Tiago},
  booktitle={Proceedings of the 14th International Conference on Model-Based Software and Systems Engineering (MODELSWARD 2026)},
  pages={100-100},
  year={2026},
  organization={Springer}
}
  booktitle={ModelsWard 2026},
  year={2026}
}
```

