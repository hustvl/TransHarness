# Run the three-stage workflow

Install from this repository on Linux with Python 3.12+ and Docker. For repeated runs, use a new output directory.

```bash
RUNNER='datacurve-pier==0.3.1'  # Use harbor==0.25.0 for Terminus 2.
python -m pip install -e '.[evolution,native,test]' "$RUNNER"
docker build -t transharness-worker:latest -f docker/Dockerfile.worker .
```

Use Pier for Mini-SWE, Qwen Code, DeepSeek Harness, and ZCode, and Harbor for Terminus 2. The [native setup guide](native-harnesses.md) covers the native runtime dependencies. Set model credentials in the environment. The JSON templates contain model and runtime settings.

For Mini-SWE and Terminus 2 with a different OpenAI-compatible provider, set the model to `openai/<model-id>` and set `OPENAI_API_KEY` in the environment. Put the endpoint in `agents[0].kwargs.model_kwargs.api_base` for Mini-SWE or `agents[0].kwargs.llm_call_kwargs.api_base` for Terminus 2. Use the provider's supported reasoning options in the same settings.

## 1. Collect source trajectories

Download the [evolution set](https://huggingface.co/datasets/hustvl/TransHarness) and extract `evolution-set.tar.gz` under `data/`. The archive provides `evolution-set/tasks/` and `evolution-set/tasks.json`. Set the model, reasoning effort, and provider in the matching config. This example records three attempts for each source task and writes the indexed source archive.

```bash
transharness-collect --harness mini-swe \
  --config configs/evaluation/mini-swe-base.json \
  --tasks data/evolution-set/tasks \
  --task-manifest data/evolution-set/tasks.json \
  --output runs/source --attempts 3 --concurrency 4 --run
```

The archive is written to `runs/source/archive`. To index a previously scored job, use the same command with `--job PATH/TO/JOB`, `--task-manifest`, `--attempts`, and `--output`. A job has one subdirectory per attempt containing `result.json` and the `agent/` records. The importer indexes engine failures and preserves the native event sidecars used by each backend. For ZCode it requires `agent/native-run.json` when preparing native replay. DeepSeek Harness uses `agent/notifications.jsonl`.

For your own tasks, put each task folder's name in the manifest's `tasks[].name`. For repository-backed tasks, include `org` and `repo` so the shared evolution backend checks candidates for source repository names as well as task names.

## 2. Evolve the harness

The shared backend applies to Mini-SWE and Terminus 2. Write the construction model settings in a copy of `configs/baseline-settings.json` and set the matching `--key-env`.

```bash
transharness-evolve --harness mini-swe \
  --archive runs/source/archive \
  --baseline-settings configs/baseline-settings.json \
  --output runs/evolution --concurrency 2 --run
```

By default the command constructs from the first success–failure pair of each eligible task. Repeat `--pair pair-0001` to choose particular pairs, or omit `--run` to inspect the proposed pairs with no model calls. Authoring, review, replay, independent semantic selection, and composition share this single entry point. Selected policies appear in `runs/evolution/bundle`. An empty selection produces the selection record and leaves the bundle unset.

For short integration checks, set `agent_config.wall_time_limit_seconds` and `agent_config.step_limit` in the shared settings. Native backends use `session_timeout_seconds` (DeepSeek Harness) or `timeout_ms` (ZCode). Reaching a limit before submission or failing the worker stops the run with a diagnostic. Inspect the role summary and worker log in the output directory before retrying with a fresh output path.

For DeepSeek Harness or ZCode, change `--harness` and supply its `configs/evolution/<harness>.json` with `--config`. The native backend creates TypeScript policies and validates them with the native runtime. See [native setup](native-harnesses.md) for prerequisites. Model names are configurable independently from harness selection. Source records need to come from the matching base harness.

## 3. Evaluate a policy bundle

Use the target benchmark's task directory and the configuration for the same harness. A generated or frozen collection is accepted by the same flag. For Mini-SWE, the command exports the runtime files automatically if needed.

```bash
transharness-evaluate --harness mini-swe \
  --config configs/evaluation/mini-swe.json \
  --tasks data/benchmark-tasks --bundle runs/evolution/bundle \
  --output runs/target --attempts 3 --concurrency 4 --run
```

The benchmark runner executes the original task verifiers. Raw job output and `score.json` are written locally. Omit `--run` to validate the runner and freeze its configuration before spending any tokens. Base evaluation uses the base config without a bundle. The native harnesses also support a single prepared workspace via `--cwd` and `--instruction`, which produces a trajectory. Use the scored runner to report benchmark results.

For a cold-start check, run one task with `environment.force_build` set to `true`. If a benchmark verifier fetches its interpreter or test dependencies at runtime, preinstall the same versions in the task image when those downloads are unreliable.
Mini-SWE installs its pinned agent during setup on Docker Compose tasks. Use a task image with Python and pip, or an image that already provides the pinned Mini-SWE and LiteLLM versions.

## Switch models or harnesses

Use `examples/configure_evaluation.py` to prepare a local configuration for another published bundle. Select the matching runner at installation and use the same harness ID in the configuration command, in the `--bundle` path, and when calling `transharness-evaluate`. The commands below set `FAMILY`, `COLLECTION`, `HARNESS`, and `CONFIG` for the evaluation example.

### Mini-SWE and Terminus 2

For DeepSeek, set `DEEPSEEK_API_KEY`. For Terminus 2, install Harbor and change `HARNESS` to `terminus-2`.

```bash
FAMILY=deepseek
COLLECTION=deepseek-flash-1017
HARNESS=mini-swe
CONFIG="runs/configs/$COLLECTION-$HARNESS.json"

python examples/configure_evaluation.py --family "$FAMILY" --harness "$HARNESS" \
  --output "$CONFIG"
```

For Qwen or GLM, set `OPENAI_API_KEY` to the key for your OpenAI-compatible provider and set `MODEL_ID` and `API_BASE_URL` to the matching model and base URL. For GLM, change `FAMILY` to `glm` and `COLLECTION` to `glm-flash`.

```bash
FAMILY=qwen
COLLECTION=qwen-flash
HARNESS=mini-swe
CONFIG="runs/configs/$COLLECTION-$HARNESS.json"

python examples/configure_evaluation.py --family "$FAMILY" --harness "$HARNESS" \
  --model-id "$MODEL_ID" --endpoint "$API_BASE_URL" --output "$CONFIG"
```

The templates default to `max` for DeepSeek and GLM and `xhigh` for Qwen. When using a provider with a different effort scale, pass its supported level with `--reasoning-effort`.

### Native harnesses

Build the runtime and set credentials as described in the [native setup guide](native-harnesses.md). The configuration command takes `--family`, `--harness`, and `--output` as above, plus the options below.

| Family | Harness ID | Collection | Runtime options |
| :--- | :--- | :--- | :--- |
| `qwen` | [`qwen-code`](native-harnesses.md#qwen-code) | `qwen-flash` | `--runtime "$QWEN_RUNTIME" --model-id "$MODEL_ID" --endpoint "$API_BASE_URL"` |
| `deepseek` | [`deepseek-harness`](native-harnesses.md#deepseek-harness) | `deepseek-flash-1017` | `--checkout "$DSH_CHECKOUT" --sdk "$DSH_SDK"` |
| `glm` | [`zcode`](native-harnesses.md#zcode) | `glm-flash` | `--checkout "$ZCODE_CHECKOUT"` |

### Select tasks and run

Set `TASKS` to a benchmark's `tasks/` directory or to a directory containing only the tasks you want to run. For a one-task Terminal-Bench 2.1 check:

```bash
mkdir -p data/quickstart/terminal
git clone --depth 1 https://github.com/harbor-framework/terminal-bench-2-1.git data/terminal-bench-2-1
cp -a data/terminal-bench-2-1/tasks/cancel-async-tasks data/quickstart/terminal/
TASKS=data/quickstart/terminal
```

With `COLLECTION`, `HARNESS`, and `CONFIG` set for your configuration:

```bash
transharness-evaluate --harness "$HARNESS" --config "$CONFIG" \
  --tasks "$TASKS" --bundle "policies/$COLLECTION/$HARNESS" \
  --output "runs/quickstart-$COLLECTION-$HARNESS" --attempts 1 --concurrency 1 --run
```

For base evaluation, prepare a separate configuration with `--base` and omit `--bundle` from the evaluation command. Use a fresh output path each time.

## Profiles

- **Mini-SWE:** `configs/evaluation/mini-swe-base.json` for collection and base evaluation, `mini-swe.json` for evolved evaluation. Use the shared evolution config.
- **Terminus 2:** `terminus-2-base.json` and `terminus-2.json`. Use the shared evolution config.
- **Qwen Code:** `qwen-code.json` for collection and evaluation, and `configs/evolution/qwen-code.json` for native JavaScript evolution.
- **DeepSeek Harness and ZCode:** `configs/evaluation/<harness>.json` for collection and evaluation, `configs/evolution/<harness>.json` for evolution.

Frozen policies are under `policies/<model>/<harness>`. The pinned test environment for Python 3.14 is recorded in `requirements/evolution-python314.txt`. Run `python -m pytest -q` for the Python tests and `node --experimental-vm-modules tests/test_native_policies.mjs` for native policy checks.
