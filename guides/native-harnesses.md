# Native harness setup

Choose a harness through `--harness` on [the three public commands](workflow.md). Install the matching runner in the Python environment that contains TransHarness. Keep credentials in the environment or in a private provider file outside the release. Benchmark images must support the runtime and its native dependencies.

## Terminus 2

Install Harbor with Terminus 2 available. Use `configs/evaluation/terminus-2-base.json` for collection and `configs/evaluation/terminus-2.json` with `--bundle` for evaluation. The policy worker preserves shared terminal observations and unknown command exit status. Set the model and provider settings in both configurations.

## Qwen Code

Qwen Code uses the server runtime pinned in `transharness/native/qwen_code/runtime/runtime-pins.json`: CLI 0.26.5, Node 22.23.4 and Acorn 8.15.0. On Linux x86-64, install `patchelf`, then prepare the external runtime:

```bash
python -m transharness.native.qwen_code.runtime.runtime build --root /path/to/qwencode-runtime/0.26.5
```

Point `native.runtime` in `configs/evaluation/qwen-code.json` to that directory. The runner mounts it read-only at `/opt/qwen`; native JavaScript hooks load the bundle's JavaScript plugins. The `model_name` field sets the model, `cli_settings` contains native CLI options, and `endpoint` specifies the provider. Set `OPENAI_API_KEY` or `QWEN_API_KEY` for Pier trials.

For evolution, use `configs/evolution/qwen-code.json`. Collection preserves each native `run-settings.json`. Construction uses that captured baseline for the author, simple reviewer, one optional rework and independent semantic selector. It keeps the first win/loss pair per task and all other pairs for replay. The final bundle must pass combined replay and a scripted local CLI integration check; these checks make no provider API calls.

## ZCode

Use the [pinned ZCode revision](https://github.com/zai-org/ZCode/commit/b95ebaffeab641907b38652f45c1502bd762972d) with Node.js 24.14 and pnpm 10.33.2. Prepare two checkouts. Apply `transharness/native/zcode/evolution.patch` to both. Apply `transharness/native/zcode/streaming.patch` only to the checkout used for collection and evaluation. In each checkout, run:

```bash
pnpm --filter @zcode/bootstrap... install --frozen-lockfile --ignore-scripts
pnpm --filter @zcode/bootstrap... build
```

In the collection and evaluation checkout, also build `@zcode/cli` to materialize its provider configuration:

```bash
pnpm --filter @zcode/cli... install --frozen-lockfile --ignore-scripts
pnpm --filter @zcode/cli build
```

Point `native.checkout` and `native.node` in `configs/evaluation/zcode.json` at the built checkout and Linux Node executable. Set `native.builtin_provider_file` to the official bundled provider config, and set `ZAI_API_KEY` or the environment key selected by `provider_key_env`. The command compiles the selected native policy bundle before the benchmark runs.

For `transharness-evolve --harness zcode`, point `checkout` in `configs/evolution/zcode.json` to the construction checkout. The author, reviewer, and semantic selector use the configured provider and write native TypeScript reducers. The scorer records the native event stream needed to replay these interventions. Native evolution expects a local provider file in the upstream schema. Give it restricted permissions and set `provider_file` to its path.

## DeepSeek Harness

Check out the public [DeepSeek Harness `dsh-v0.1.5-rc.1` tag](https://github.com/deepseek-ai/deepseek-harness/tree/dsh-v0.1.5-rc.1). Use Node.js 24, pnpm 11.7.0 and the Rust toolchain. Build the pinned dependencies in the upstream checkout:

```bash
pnpm install --frozen-lockfile --ignore-scripts
pnpm run build:lib:host
pnpm run build:native-system
```

Prepare a separate SDK directory on Linux. Include the CPython versions used by the benchmark images and by the construction container. For example, to cover Python 3.12 and 3.13 on Linux x86-64:

```bash
python examples/prepare_deepseek_sdk.py /path/to/dsh-sdk --python-version 3.12 --python-version 3.13
```

Point `native.checkout`, `native.node`, and `native.sdk` in `configs/evaluation/deepseek-harness.json` to those locations. Set `DEEPSEEK_API_KEY`. The scored runner mounts the pinned checkout and SDK read-only, adds the baseline patch, and loads the selected collection when given `--bundle`.

For `transharness-evolve --harness deepseek-harness`, use `configs/evolution/deepseek-harness.json` with the same runtime locations and the original evolution-set manifest. The author and reviewer see paired native trajectories and the relevant plugin contracts. Fixed compile and replay checks run outside their model context, and independent semantic selection uses the same source traces.

## Single-workspace checks

Pass `--cwd PATH/TO/WORKSPACE` and `--instruction PATH/TO/TASK.md` in place of `--tasks`. In this mode, `--config` contains the direct runtime settings. Provide a top-level object with these fields:

- **Qwen Code:** `runtime` and `settings`.
- **DeepSeek Harness:** `checkout`, `model`, `effort`, and optionally `node`.
- **ZCode:** `checkout`, `request`, and optionally `node`. The request holds `tools`, `modelSelection`, `providerFile`, and optionally `builtinProviderFile` and `timeoutMs`.

The command returns a trajectory for the workspace. Use the scored runner to apply each benchmark's verifier.
