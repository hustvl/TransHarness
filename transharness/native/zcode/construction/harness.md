# ZCode 原生策略构建与运行

Bundle 的五槽、H0、parent+add_one 和不可变 Library 复用 `transharness.native.deepseek.construction.bundle`；
运行时为 ZCode 原生循环，不调用 DSH/Cordis、不启动代理内的第二个模型循环。
候选采用显式 JSON reducer 状态，完整工具目录由 ZCode 权限链管理。

入口：register -> child -> build(gate + strict TS + source/runtime hashes) -> replay -> run -> audit。
propose 导出仅含观察事实和五槽契约的任务包；check 接收 author/reviewer 的 JSON+TS 产物，经过同一 gate/build。
配对轨迹用 pack/pair 输入诊断与提案，禁止把评分或未来观察送入候选。
原生名称、参数、success、isError 和 shell exit 独立记录；不做大小写猜测或分数补值。

sourceSha256 由不可变源文件计算，manifest digest 包括 lineage、槽顺序、源码和编译结果及 runtime identity。
加载检查所有摘要，拒绝漂移。注册禁止覆盖，构建目标禁止复用。
候选 gate 使用 TypeScript AST，禁止 I/O globals、动态 import 和非 type 外部导入；
这是受信任本地候选的约束校验，不是恶意代码执行沙箱。

context_mgmt 使用完整文本区间排列表示“重排保信息”；不能替换字节、删结果或改工具状态。
回放保存 originalView、接受后 view、原生 protectedContent；不得对接受后 view 重复投影。
未记录的 raw/保护状态保持未知，不能推断；缺少保护证据时拒绝 context_mgmt 回放。
未配置候选的槽保持为空。测试候选用于验证接口，不作为已评估策略。

离线 replay 验证接口和触发；任务效果由独立评测验证。

## 自动提案与独立筛选

`session.py` 实现基于轨迹证据的诊断、独立审核、仅文案修正和最多一次返工。生成每题固定第一对，候选从 H0 独立出发；ATIF 原文或完整原生 messages/nativeEvents 保留作事实证据，wrong_action_steps 使用 replay events 的零基索引。

`candidate_check.py` 通过 gate/strict TS/native replay 验证缺陷来源和精确 intervention，统计其他题 win/lose 两侧的运行相关触发，startup 不计数。`selection.py` 在独立输出目录执行回放阈值筛选，再用全新 H0 会话审查 diagnosis/carry_over/instruction，三项全 pass 才合并。协议函数、筛选规则和来源校验信息分别见 `protocol.py`、`selection-rules.json` 和 `source.json`。

原生会话的文件系统隔离使用 bwrap 只挂载分配资料；独立筛选不挂载宿主语料/统计且输入只读。该部署不等同于 Mini 的无密钥、无网络工具容器。运行时仍只有 ZCode 原生循环。使用方式见 `guides/native-harnesses.md` 和 `guides/workflow.md`。

固定的 ZCode 0.17.1 运行时采用 atif-observable-v1 契约。raw/isError 输入仅用于原生输入的回归兼容；候选使用 atif-observable-v1。工具记录只提供 callId/name/input/view 和可空的 success/returncode/protectedContent。失败或未知状态不能触发观察提示；未知或受保护内容不能重排。原生 success 与 shell exit 保持独立。工具拒绝按相同参数仅一次，completion 按候选每会话仅引导一次，与 Mini 的固定边界一致。原生和离线共用 EvolutionSession；不新增模型循环或修改原生工具结果、权限及硬预算。
