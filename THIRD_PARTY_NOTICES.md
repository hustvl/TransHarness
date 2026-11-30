# Third-party notices

Original TransHarness code is licensed under the [MIT License](LICENSE),
Copyright (c) 2026 TransHarness contributors. Third-party files and portions
retain their original copyrights and licenses; the root license does not
replace those terms. The Python distribution's `MIT AND Apache-2.0` license
expression accounts for the original code and the included third-party material.

## Included components and upstream-derived material

| Component | Included material | Upstream license | Local license copy |
| --- | --- | --- | --- |
| DeepSeek Harness Python SDK | `transharness/native/deepseek/sdk/` | MIT; Copyright (c) 2026 DeepSeek | [SDK LICENSE](transharness/native/deepseek/sdk/LICENSE) |
| ZCode integration | `transharness/native/zcode/`, including patches and upstream contract references | Apache-2.0 | [ZCode UPSTREAM-LICENSE](transharness/native/zcode/UPSTREAM-LICENSE) |
| Qwen Code integration | Upstream prompt, tool and harness references in `transharness/native/qwen_code/construction/reference/` | Apache-2.0; Copyright 2025 Google LLC and Qwen | [Qwen Code UPSTREAM-LICENSE](transharness/native/qwen_code/UPSTREAM-LICENSE) |
| Acorn 8.15.0 | `policies/qwen-flash/qwen-code/code/vendor/acorn.mjs` | MIT; Copyright (C) 2012-2022 by various contributors | [Acorn LICENSE](policies/qwen-flash/qwen-code/code/vendor/acorn.LICENSE) |

### DeepSeek Harness

The SDK is from [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness),
version `0.1.5-rc.1`; the public source is pinned to
[`183f08e9c6dde7e36cd2318eaee70b0da08fb35e`](https://github.com/deepseek-ai/deepseek-harness/tree/183f08e9c6dde7e36cd2318eaee70b0da08fb35e).
The original MIT notice is retained alongside the SDK. Source and runtime pins
are recorded in `transharness/native/deepseek/upstream.json`.

### ZCode

The integration targets [ZCode 0.17.1](https://github.com/zai-org/ZCode/tree/b95ebaffeab641907b38652f45c1502bd762972d),
commit `b95ebaffeab641907b38652f45c1502bd762972d`. The patches add the native
intervention runtime and streaming/cancellation support. Construction references
include upstream contracts and runtime interfaces. Upstream-derived portions
remain under Apache-2.0, with the upstream license retained locally.
Dependencies installed with ZCode retain their
[upstream third-party notices](https://github.com/zai-org/ZCode/blob/b95ebaffeab641907b38652f45c1502bd762972d/THIRD-PARTY-NOTICES.md).

### Qwen Code

The integration targets [Qwen Code 0.26.5](https://github.com/QwenLM/qwen-code/tree/db0e4e24a0d89b211b2a15f4af2be22adac71dfc),
commit `db0e4e24a0d89b211b2a15f4af2be22adac71dfc`. The CLI and Node.js runtime
are installed separately. Upstream-derived construction references are included
in this repository; the original Apache-2.0 license and copyright statements
are retained in `transharness/native/qwen_code/UPSTREAM-LICENSE`. Source hashes
and runtime pins are recorded in `transharness/native/qwen_code/source.json`
and `transharness/native/qwen_code/runtime/runtime-pins.json`.

### Acorn

The native Qwen policy bundle includes the Acorn 8.15.0 JavaScript parser from
[acornjs/acorn](https://github.com/acornjs/acorn/tree/8.15.0). Its MIT notice is
retained beside `acorn.mjs`. The upstream
[AUTHORS list](https://github.com/acornjs/acorn/blob/8.15.0/AUTHORS) identifies
the contributors referenced by that notice.

## Separately installed dependencies and data

Mini-SWE-Agent, DeepSeek Harness, Qwen Code, ZCode, Node.js, Pier/Harbor,
LiteLLM and other installed dependencies retain their own licenses and notices.
Dependencies downloaded when building a runtime are not relicensed by this
repository.

Task datasets, verifiers, trajectory archives, model weights and the paper are
separate materials. Their accompanying licenses and source notices apply;
the code license does not relicense them.
