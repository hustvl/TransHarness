<p align="center">
  <img src="docs/assets/mark.svg" width="80" height="80" alt="">
</p>

<h1 align="center">TransHarness</h1>
<p align="center"><strong>From Benchmark Overfitting to Transferable Harness Evolution</strong></p>
<p align="center">
  Tianze Xia<sup>†</sup>, Zimo Wang<sup>†</sup>, Heng Tong<sup>†</sup>, Zhaoxiang Liu, Shiguo Lian,<br>
  Fan Huang, Wenyu Liu, Yunchao Wei, Xinggang Wang<sup>*</sup><br>
  <sub>† Equal contribution · * Corresponding author</sub>
</p>

<p align="center">
  <a href="https://arxiv.org/abs/2611.33757"><img src="https://img.shields.io/badge/arXiv-2611.33757-b31b1b?logo=arxiv&amp;logoColor=white" alt="arXiv:2611.33757"></a>
  <a href="https://hustvl.github.io/TransHarness/"><img src="https://img.shields.io/badge/Project%20Page-Visit-475569" alt="Project page"></a>
  <a href="https://huggingface.co/datasets/hustvl/TransHarness"><img src="https://img.shields.io/badge/Hugging%20Face-Evolution%20Set-FFD21E?logo=huggingface&amp;logoColor=FFD21E&amp;labelColor=30363D" alt="Hugging Face evolution set"></a>
  <a href="https://paperswithcode.co/api/v1/papers/2611.33757/leaderboard-badge-link?eval=51445"><img src="https://paperswithcode.co/api/v1/papers/2611.33757/leaderboard-badge.svg?eval=51445&amp;live=1" height="20" alt="Papers with Code: live ranking on Terminal Bench 2.1"></a>
  <a href="https://paperswithcode.co/api/v1/papers/2611.33757/leaderboard-badge-link?eval=51444"><img src="https://paperswithcode.co/api/v1/papers/2611.33757/leaderboard-badge.svg?eval=51444&amp;live=1" height="20" alt="Papers with Code: live ranking on DeepSWE"></a>
</p>

## News

- **2026-11-30** · We release the code, nine evolved harness configurations, and the independent [evolution set](https://huggingface.co/datasets/hustvl/TransHarness).
- **2026-11-25** · The [TransHarness paper](https://arxiv.org/abs/2611.33757) is available on arXiv.

## Overview

TransHarness learns when and how a coding-agent harness should intervene from successful and failed executions of the same source task. Each policy combines a trigger over the current event and execution history with guidance grounded in the current task.

Cross-task replay checks when a candidate activates, and an independent semantic review checks its diagnosis and whether its guidance depends on a source-specific solution. The selected policies are composed into the base harness and frozen before evaluation on new benchmarks.

<p align="center">
  <img src="docs/assets/method.svg" width="760" alt="TransHarness method. Contrast source executions, refine and select intervention policies, and apply them in context.">
</p>

## Results

TransHarness reaches **76.4% on DeepSWE v1.1** and **95.5% on Terminal-Bench 2.1**.

<p align="center">
  <img src="docs/assets/table-1.svg" width="880" alt="Paper Table 1. Model and harness success rates on DeepSWE v1.1 and Terminal-Bench 2.1.">
</p>

## Quick Start

This example evolves Mini-SWE with DeepSeek and evaluates the result on one DeepSWE task. Run from the repository root on Linux with Python 3.12+, Git, Docker, and `DEEPSEEK_API_KEY` set in your environment. Download and extract the [evolution set](https://huggingface.co/datasets/hustvl/TransHarness) before collecting source trajectories.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[evolution,native]' 'datacurve-pier==0.3.1'
docker build -t transharness-worker:latest -f docker/Dockerfile.worker .

mkdir -p data
curl -fL https://huggingface.co/datasets/hustvl/TransHarness/resolve/main/evolution-set.tar.gz \
  -o data/evolution-set.tar.gz
tar -xzf data/evolution-set.tar.gz -C data
```

### 1. Collect source trajectories

Run the base harness three times per task on the evolution set.

```bash
transharness-collect --harness mini-swe \
  --config configs/evaluation/mini-swe-base.json \
  --tasks data/evolution-set/tasks --task-manifest data/evolution-set/tasks.json \
  --output runs/source --attempts 3 --run
```

### 2. Evolve the harness

Use the scored archive from step 1 to learn policies from tasks with both a successful and a failed execution.

```bash
transharness-evolve --harness mini-swe \
  --archive runs/source/archive --baseline-settings configs/baseline-settings.json \
  --output runs/evolution --run
```

Policies that pass selection are written to `runs/evolution/bundle`.

### 3. Evaluate on a target task

Choose any task in the DeepSWE checkout. The example below uses one target task and one attempt.

```bash
git clone --depth 1 -c core.autocrlf=false https://github.com/datacurve-ai/deep-swe.git data/deep-swe
mkdir -p data/quickstart/deepswe
TARGET_TASK=koota-query-predicates
cp -a "data/deep-swe/tasks/$TARGET_TASK" data/quickstart/deepswe/

transharness-evaluate --harness mini-swe \
  --config configs/evaluation/mini-swe.json --tasks data/quickstart/deepswe \
  --bundle runs/evolution/bundle \
  --output runs/quickstart --attempts 1 --run
```

The benchmark verifier score is written to `runs/quickstart/score.json`. Keep shell scripts in LF format if you stage the tasks on Windows before transferring them to Linux. For the paper protocol, use the full target benchmark and three attempts per task. See the [workflow guide](guides/workflow.md) and [configuration examples](guides/workflow.md#switch-models-or-harnesses).

## Released Harnesses

Each link contains the final intervention policies for a model and harness from the paper. The [native setup guide](guides/native-harnesses.md) shows how to run DeepSeek Harness, Qwen Code, and ZCode with their upstream runtimes. To try a released strategy, skip to step 3 and pass its policy directory to `--bundle` with the matching evaluation config.

| Harness | DeepSeek | Qwen | GLM |
| :--- | :---: | :---: | :---: |
| Mini-SWE | [Policies](policies/deepseek-flash-1017/mini-swe) | [Policies](policies/qwen-flash/mini-swe) | [Policies](policies/glm-flash/mini-swe) |
| Terminus 2 | [Policies](policies/deepseek-flash-1017/terminus-2) | [Policies](policies/qwen-flash/terminus-2) | [Policies](policies/glm-flash/terminus-2) |
| DeepSeek Harness | [Policies](policies/deepseek-flash-1017/deepseek-harness) | — | — |
| Qwen Code | — | [Policies](policies/qwen-flash/qwen-code) | — |
| ZCode | — | — | [Policies](policies/glm-flash/zcode) |

## Citation

```bibtex
@misc{xia2026transharness,
  title         = {TransHarness: From Benchmark Overfitting to Transferable Harness Evolution},
  author        = {Xia, Tianze and Wang, Zimo and Tong, Heng and Liu, Zhaoxiang
                   and Lian, Shiguo and Huang, Fan and Liu, Wenyu and Wei, Yunchao
                   and Wang, Xinggang},
  year          = {2026},
  eprint        = {2611.33757},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  url           = {https://arxiv.org/abs/2611.33757}
}
```

## Contact

For questions about TransHarness, contact Tianze Xia at [xiatianze@hust.edu.cn](mailto:xiatianze@hust.edu.cn).

## License

The original TransHarness code is licensed under the [MIT License](LICENSE). Included upstream components retain their own licenses, documented in the [third-party notices](THIRD_PARTY_NOTICES.md).
