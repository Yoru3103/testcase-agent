# 代码审查 Phase 1–2 实现与 AI 交接报告

本报告描述仓库中已实现的独立审查能力、数据契约、运行方式、验证证据和已知边界。面向人的概览和流程图见 [overview.html](overview.html)；此处保留继续开发所需细节。实现日期为 2026-12-01。

## 实现范围与方案差异

已实现 C 文件／目录审查、显式接口资料、源码快照、Tree-sitter 语法切分与重叠行窗口降级、模型结构化候选、确定性定位核查、受控白名单、诊断归档、JSON／Markdown 报告，以及修改后源码快照＋文本 patch 的增量输入。

Phase 2 选用 **Cppcheck 2.10** 一个真实工具，提供专用镜像及显式目标配置。没有同时安装 GCC Analyzer 和 Clang-Tidy；新增其他工具需要适配执行与诊断，而非仅填写 YAML。

编排使用显式 Python 阶段顺序：`prepare → context → static_check → analyse_and_verify → report`。保留现有 LangGraph 依赖，但本次没有再引入图执行状态，模型不能改变流程、选择工具或提交 shell 命令。

不包含协作者用例 Schema、测试草案导出、自动修复、SARIF、Git／SVN 命令执行、全局调用图、语义数据流证明、SDK 重建或 FVP／实板执行。原有 `build-case` 和相关脚本不改动。

## 目录与职责

| 路径 | 职责 |
| --- | --- |
| `src/testcase_agent/codebase/snapshot.py` | 范围校验、根目录约束、UTF-8 文本复制、头文件查找、哈希清单 |
| `src/testcase_agent/codebase/patch.py` | 两方文本 Unified Diff 解析、Git／SVN 文件头、修改后 hunk 核对 |
| `src/testcase_agent/review/models.py` | 请求、快照、单元、模型候选、发现、诊断、工具结果及总报告契约 |
| `review/context.py` | 函数及文件剩余行切分；附带资料、头文件、文件内上下文与 patch 片段 |
| `review/prompts.py` | 固定审查要求、证据 ID、模型 JSON Schema；把源码和资料视为数据 |
| `review/rules.py` | Prompt 指引与带原因、负责人、复审日期的路径级白名单 |
| `review/verifier.py` | 核查主文件、范围、精确代码片段和引用；关联同位置的真实工具诊断 |
| `review/runner.py` | 固定流程、预算、重试计数、归档、状态聚合 |
| `review/report.py` | 机器报告和可读报告，转义不可信内容 |
| `sandbox/static_check.py` | Cppcheck 容器配置、隔离执行、超时清理、输出限额、XML 诊断归一化 |
| `agent/llm.py` | 保留 TextModel 接口；增加 Profile、结构化输出及受限网络重试 |
| `scripts/evaluate_review.py` | 冻结样例的真实静态工具／真实模型基线入口，无假模型准确率模式 |
| `scripts/render_review_docs.py` | 可复现生成中文矢量轮廓 SVG 和 PNG |

## 安装和最短运行路径

在仓库根目录运行：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --constraint constraints.txt '.[review-dev]'
docker build -f docker/Dockerfile.code-review -t testcase-agent/code-review:1 .
```

不依赖模型的真实工具验证：

```bash
.venv/bin/testcase-agent review \
  --source-root tests/review/dev_fixtures \
  --paths null_pointer.c \
  --static-only --static-check required \
  --analysis-config config/review/analysis-generic32.json
```

不安装项目包时，可在上述调用中将 `.venv/bin/testcase-agent` 换成 `PYTHONPATH=src .venv/bin/python -m testcase_agent.cli`。

模型审查，使用已配置的 OpenAI 兼容部署：

```bash
export TESTCASE_LLM_PROVIDER=local
export TESTCASE_LLM_BASE_URL=http://localhost:8080/v1
export TESTCASE_LLM_MODEL=实际部署模型ID
# 需要鉴权时，在运行环境配置 TESTCASE_LLM_API_KEY。
.venv/bin/testcase-agent review \
  --source-root /absolute/sdk-source \
  --paths src/driver.c \
  --docs include/driver.h docs/driver-contract.txt
```

支持 `--model-profile config/review/model-local.example.json`；实际使用前替换部署参数。DeepSeek 使用相同环境变量和 `provider=deepseek`，Key 仅从环境读取。

同时运行模型和工具时，增加 `--static-check required --analysis-config /path/to/target.json`。`off` 表示未请求工具；`auto` 失败时仍尝试模型但整次结果为 partial；`required` 工具未完成则终止并输出 failed 报告。

`--static-only` 只运行静态检查，不调用模型，也不将诊断伪装成模型 Finding。诊断在 `coverage.tools_executed[].diagnostics` 和可读报告中保留。

退出码：`0=completed`，`2=partial`，`1=failed`。这是执行状态，不是缺陷门禁；有缺陷诊断且执行完整仍可能返回 0。暂不提供自动批准代码的逻辑。

## 输入、快照与上下文

- `--source-root` 必须是现有目录；`--paths` 相对该根目录，默认 `.`。受审文件只接受 `.c/.h`，以 UTF-8／UTF-8 BOM 解码。
- `--docs` 接受显式 UTF-8 文本或头文件；相对路径也以 source-root 为基准。其他文档格式需先转换。显式根目录外资料会复制到 `__review_docs__/`，不允许借源码路径越界读取。
- 排除 `.git/.svn/.aws/.codex/.agents/.venv`、构建目录和运行产物等。目录排除、非目标文件、二进制、大小限制和符号链接处理都有记录。输出根目录不能等于源码根目录。
- 每个运行创建独立副本，文件设为只读，哈希基于复制的原始字节。模型和工具消费同一份快照；后续读取及结束前重新核对。原目录后续变化不改变本次输入。它不是原始目录的事务性文件系统快照。
- 默认单文件上限 512 KB、总快照 16 MB；超限记录缺口。引用链查找限制在源码根目录和显式 include_dirs 内，系统头文件不复制。
- Tree-sitter 构造函数范围，并保留函数以外的声明等行；大范围分块，窗口重叠。语法失败按行降级并标记 partial。没有完整预处理、别名分析和调用图。
- 显式资料、头文件、同文件其他行和 patch 片段按字节预算纳入。未纳入项记录在单元及总报告；不会静默截断主代码后继续称作完整审查。
- 总体状态偏保守：降级、上下文遗漏、必需输入跳过、未完成单元或请求的工具未完成均不能成为完整模型审查。

## Patch 输入的准确含义

```bash
.venv/bin/testcase-agent review \
  --source-root /absolute/modified-source \
  --paths src \
  --diff-file /absolute/change.patch \
  --head-manifest /absolute/head-sha256.json
```

`head-sha256.json` 是路径到完整文件 SHA-256 的对象，例如 `{"src/driver.c":"64位十六进制哈希"}`。被修改文件必须包含在 --paths 所选范围内。

解析器验证 hunk 计数、新侧上下文和新增行与复制后源码一致；提供 manifest 时还核对每个修改后文件的完整哈希。未提供 manifest 可运行，但明确标为 partial：仅 hunk 匹配不足以证明整个文件的目标版本。manifest 是调用者提供的内容断言，不是对远端提交身份的认证。

模型审查整个被修改文件，不局限于改动行；预算允许时附带 patch 的旧／新片段。`changes.json` 保存新旧 hunk 行范围，`input.patch` 保存原始输入；没有宣称构建了所有行的双向映射。旧版完整文件、跨文件影响和调用方传播不在当前覆盖范围。

支持普通文本修改和有文本 hunk 的新增文件。删除文件、重命名／复制、模式变更、二进制、combined diff、SVN 属性变更、特殊转义路径等明确失败。复杂导出和仅补丁模式暂不猜测解析；需提供受支持文本补丁及修改后源码。

## 模型适配与预算

用户已启动本地 Qwen3-0.6B Q8_0 CPU 容器。实际验证地址为 `http://127.0.0.1:8080/v1`，模型 ID 为 `review-smoke`，服务上下文为 16384，单并发。健康检查、真实短推理与项目 `llm-smoke` 均通过，证据见 [model-smoke.json](validation/model-smoke.json)。没有据此宣称完整 review 的结构化输出或语义质量验收完成。检查方法见 [LOCAL_MODEL_CHECK.md](LOCAL_MODEL_CHECK.md)。

`TextModel.complete(system, prompt, max_tokens=512)` 保持向后兼容。review 优先使用额外的 `complete_json`，未实现时仍可使用 TextModel。现有 llm-smoke 和 build-case 分发保留。

Profile 明确 provider、base_url、model_id、量化／服务／模板标识、context_window、输出上限、超时、网络重试、温度、结构化模式及 reasoning_mode。未知部署信息保留 `unknown`，不伪称自动探测。

结构化模式支持 `prompt/json_object/json_schema`，必须按实际端点能力选择；默认 prompt，不对服务器支持能力作保证。每个单元的生成 Schema 限制主文件、审查规则 ID、行范围及允许的证据 ID；静态工具规则用 `tool_rule_id` 表达，避免与候选的审查 `rule_id` 混淆。主源码以 `primary_lines[{line,text}]` 传入，行号与原文分开。以上约束帮助生成，不替代独立核查。

最终文本与 reasoning_content 分离，不用正则删除 `<think>`。如果服务把推理混进最终文本，JSON 校验可能失败，应修正部署配置。

网络重试只针对连接异常、429 和 5xx，默认 0、最大 3；格式重问默认 1、最大 3，各自计数。任务时间预算控制请求超时和重试等待；工具超时另受同一总 deadline 约束，清理有额外最多 10 秒等待。

Token 预算以 UTF-8 字节数作保守估算，并预留最大输出及配置的网络尝试次数；不是针对所有 tokenizer 的形式化上界，也不是实际账单。服务返回的 usage 单独记录。完整 Prompt（含 Schema／资料）超过估算窗口会拒绝该单元，而非隐式截断。

默认预算：100 个模型单元、上下文 24000 字节、输出 2048 token、600 秒、预留估算 200000 token。超过单元数仍保留计划分母和未审单元记录，但不为这些单元构造昂贵的附加上下文。上下文文本复用缓存，磁盘完整性另行核对；遗漏项过多时用 manifest 与 evidence_ids 的差集表示。Profile 的输出上限与上下文窗口必须匹配。

## 工具执行与目标配置

`AnalysisTarget` 要求显式 target_id、platform、C 标准；可配置宏和相对 include_dirs。`analysis-generic32.json` 仅是普通 C11／32 位样例配置，不是 Cortex-M85 或其他板卡的完整 ABI／硬件配置。

镜像使用 Debian Bookworm 的 `cppcheck=2.10-2`。执行前记录镜像 ID 与 Cppcheck 版本，实际按不可变本地镜像 ID 调用，不在运行时拉取。通过数组参数执行固定程序，不使用模型命令或 shell 插值。

容器：源码只读挂载、无网络、只读根文件系统、非 root 用户、移除 capabilities、no-new-privileges、PID／内存／CPU 限额、临时 tmpfs。stdout／stderr 各上限 2 MB。超时或异常后清理本次命名容器；清理未确认会保留限制项。

Cppcheck 退出码与诊断分开：退出 0 仍可包含缺陷告警。无效 XML、非预期退出、超时分别记录；missing include、语法／配置诊断等降低完整性。原始 XML 和日志保留，诊断位置必须落在快照内。

首版推荐在有 Docker 权限的宿主 Python CLI 中运行工作流，由它启动受控检查容器。Agent 镜像可运行 review 的模型路径，但没有 Docker CLI／socket 编排能力；不要把示例中的 Agent 容器误当作已经支持容器内启动其他容器。

## 发现与运行状态

Finding 继承模型候选字段：位置、完整 code_quote、规则／类别／严重程度、标题、触发条件、当前／预期行为、影响、建议和 evidence_refs；程序附加 finding_id、file_sha256、evidence_types、evidence_status、assessment_status、verification_notes。

核查要求候选定位在当前单元主文件和主行范围内，完整源码行片段匹配，主源码引用存在；其他引用必须本次实际提供。工具引用还必须有同文件、同范围的诊断。未知规则、伪造 ID、越界或片段不符进入 rejected_candidates，并使该单元不计完整完成。

`source_referenced` 仅表示引用可核对；`tool_supported` 表示候选引用了相同位置的工具诊断。所有自动候选的 `assessment_status` 当前均为 `needs_verification`。没有 `tool_confirmed` 或自动 `reproduced`，也不因二轮模型同意而提高证据等级。

去重只合并同文件、同范围、同规则和同触发条件。白名单使用 rule_id、限定 path_glob、reason、owner 和字符串 ISO 日期 review_after；到期自动不生效，禁止全局通配放行。被抑制候选有独立记录。

`completed`：声明模式和范围完成；`partial`：有可用模型单元但有覆盖缺口；`failed`：关键前置或必需工具失败，或没有完整可用模型单元。无效候选不会被简单扔掉后输出绿色结果。静态模式按工具输入和执行状态判定，不冒充完成模型审阅。

## 产物清单

```text
output/review-<unique>/
  request.json                 # 本次请求，无 API Key
  snapshot-manifest.json       # 快照 ID、每个文件的哈希／角色／大小
  snapshot/                    # 所有消费者使用的源码／资料副本
  effective-rules.json         # 本轮生效指引和白名单
  input.patch                  # 增量模式
  head-manifest.json           # 提供时保存
  changes.json                 # 新旧 hunk 范围
  units.json                   # 精确上下文和遗漏项
  finding-schema.json
  tools/
    analysis-target.json
    image.*.log / version.*.log / cppcheck.*.log
    result.json                # 命令、版本、状态、输入、诊断与限制
  model-calls/
    U00001.0.prompt.json        # 含源码，按运行产物管理
    U00001.0.response.txt       # 最终响应，不主动混入推理字段
    U00001.0.receipt.json       # 调用摘要、Prompt 哈希、重试与 usage
  report.json
  report.md
```

网络异常只报告类型和 HTTP 状态，不记录服务返回的完整错误正文。base_url 禁止内嵌凭据／查询参数。运行目录包含受审源码和模型最终文本，应遵循原工程的访问和保留策略；整个 output 继续不入库。

## 验证与评估

```bash
.venv/bin/python -m pytest -q
TESTCASE_REVIEW_DOCKER_TESTS=1 TESTCASE_REVIEW_HTTP_TESTS=1 \
  .venv/bin/python -m pytest -q
.venv/bin/python scripts/evaluate_review.py --backend static
.venv/bin/python scripts/evaluate_review.py --backend live --model-profile /path/to/profile.json
```

普通测试不要求 Docker 和监听本机端口，相关集成测试显式跳过。全量验证需 Docker daemon 权限和 localhost 监听权限。协议测试服务器返回固定 JSON，仅验证实际 OpenAI 客户端的请求／响应、工作流和 429 重试，不是模型推理，也不计为模型准确率。

开发集在 `dev_fixtures/`；冻结评估集在 `eval_fixtures/`。评估脚本记录每个样例的状态、报告路径、预测、匹配位置／标签、耗时与调用信息。缺陷匹配一对一；所有已标注缺陷保留在召回分母，失败运行不被悄悄删除。正常文件误报率以正常文件为分母。模型语义正确性、待核实项合理性和上下文依赖样例需人工评分，脚本不虚构这些分数。

实际保存的结果与日志见 [validation/README.md](validation/README.md)。目前 Cppcheck 小样例基线和 Qwen3-0.6B 真实联通证据可用；完整 review 质量尚未评估，不能宣称 Phase 1 的真实模型质量验收已完成。

开发样例的真实 review 试跑见 [live-review-smoke.json](validation/live-review-smoke.json)。首次模型输出伪造行号前缀，第二次混用 Cppcheck 规则 ID；收紧输入与生成 Schema 后，审查规则和证据 ID 正确，但引用仍重排缩进，预期行为和建议也不可靠。核查器保持严格匹配，试跑均未产生可接受 Finding。此处是开发样例诊断，不是冻结评估集分数；后续应评估合适的代码模型。

## 后续接续顺序

1. 在已联通的模型服务上验证完整结构化 review，再用目标代码模型跑冻结集并人工核查候选；记录部署信息与基线。
2. 用真实 SDK 的 include／宏／平台资料建立专用分析目标，检查漏头文件与配置覆盖。
3. 需要时扩展编译数据库、其他检查器、更多补丁格式和旧版源码快照。
4. 与协作者明确发现到测试需求的 Schema、目标 SDK 版本及构建／执行证据契约，再接入 Phase 3。

人读文档图像以已有实现为边界。可用 `scripts/render_review_docs.py --font /path/to/NotoSansCJKsc-Regular.otf` 重建；字体只参与生成，SVG 文字已转轮廓，PNG 和 SVG 的阅读不依赖该字体。
