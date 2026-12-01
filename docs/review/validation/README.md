# Phase 1–2 验证材料

这些记录对应本次实现的执行验证，并补充了本地 Qwen3-0.6B 的真实联通结果。协议测试、短推理及静态工具基线均不能代替完整 review 的语义质量评估。

| 材料 | 说明 |
| --- | --- |
| [test-results.txt](test-results.txt) | 普通单元测试及实际 Docker／localhost 协议集成测试输出 |
| [static-baseline.json](static-baseline.json) | 9 份冻结样例的实际 Cppcheck 结果；3 个已标注缺陷、4 个正常样例计分，2 个上下文依赖样例不计分 |
| [environment.json](environment.json) | Python、依赖版本、Docker 镜像 ID 与验证范围 |
| [package-smoke.txt](package-smoke.txt) | 最终 Agent 镜像的依赖检查、非 root 可写输出和缺模型时的失败报告验证 |
| [sample-tool-result.json](sample-tool-result.json) | 实际 null_bad.c 扫描的结构化执行记录 |
| [sample-cppcheck.xml](sample-cppcheck.xml) | 对应的 Cppcheck 原始诊断 |
| [sample-snapshot-manifest.json](sample-snapshot-manifest.json) | 该次扫描所用源码的精确哈希及快照标识 |
| [model-smoke.json](model-smoke.json) | 本地模型实际健康状态、ID、短推理结果与项目 llm-smoke 输出 |
| [live-review-smoke.json](live-review-smoke.json) | 完整开发样例试跑：模型候选被拒绝、真实 Cppcheck 诊断及契约修正后的结果 |

基线中的每条 report 路径相对于运行时 `output/review-evaluation/`，该目录按原项目规则不入库。这里保留聚合基线和一份工具证据；完整源码来自仓库内的冻结样例。

复跑命令见 [实现报告](../IMPLEMENTATION.md#验证与评估)。基线是小型接入冒烟验证，不代表真实 SDK 缺陷覆盖率；候选的语义正确性和 `needs_verification` 合理性需要人工评分。
