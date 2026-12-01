# 嵌入式测试用例 Agent

Test Case Agent 面向嵌入式 SDK 和驱动工程。V1 的目标是从 SDK、目标板配置和测试用例表出发，生成 C 测试源码，经检查和交叉编译后交付目标固件、构建日志和校验值。项目同时规划 SDK／驱动代码审查入口，接收源码或 Git 差异并输出可定位的审查发现。

## 测试用例生成与构建

![V1 总体框图，展示 SDK 接入和用例构建工作流如何调用共享模型服务与 Docker 构建器](docs/images/v1-architecture.png)

- **SDK 接入**。工作流读取构建文档、头文件和已有示例，由模型提出目标板配置或适配脚本。Docker 构建器先构建原始示例，再验证替换后的测试源码确实进入固件。通过后，按 SDK 版本、目标板和工具链保存构建配置。
- **用例生成与交付**。程序解析用例步骤与判据，结合目标 SDK 的接口依据生成 C 源码。构建执行层在独立工作目录调用 Docker，收集退出码、日志和产物。能定位到用例源码的问题可触发有限修复，修复后经同一入口重新构建。
- **固件和执行证据**。构建产物、校验值和日志按用例归档。FVP 或实板运行时另行记录实际测试结果，并关联执行的固件。

当前已验证 **DeepSeek API 联通**和 **MC Embedded Runtime SDK／SSE‑320 FVP 的 C 用例交叉编译与仿真**。构建脚本复用已安装的 SDK 包，并以只读方式挂载 SDK 和 Arm 工具链。图中的自动 SDK 接入、表格驱动生成和修复属于 V1 目标流程。

| 组件 | 职责 |
| --- | --- |
| [ingest](src/testcase_agent/ingest/) | 规划解析测试用例表，追踪原始行号并检查前置条件和判据。 |
| [agent](src/testcase_agent/agent/) | 已有 OpenAI 兼容模型接口。工作流将通过这层调用 DeepSeek API 或内网模型。 |
| [sandbox](src/testcase_agent/sandbox/) | 封装固定构建入口，向工作流返回结构化构建结果。当前可以直接调用 [Docker 构建脚本](scripts/build_mc_sdk_case.sh)。 |
| [delivery](src/testcase_agent/delivery/) | 规划汇总用例状态和验证证据。现有脚本已按运行目录保存构建产物。 |

## SDK／驱动代码审查（规划）

![SDK 与驱动代码审查框图，展示准备源码上下文、运行工具、模型分析和核查证据的调用关系](docs/images/code-review-architecture.png)

代码审查接收 SDK 或驱动源码、审查范围及可用的接口和板级资料。提供 Git 差异时，优先检查变更及其影响的接口和调用方。提供了可复现的构建配置时，可在 Docker 中运行静态分析、编译或现有测试，为模型补充工具证据。

模型根据源码和工具诊断提出候选问题，工作流回查文件位置、触发条件和验证结果。每条报告项应包含路径和行号、实际行为、预期行为及依据、影响和建议。需要目标板、工具链或运行数据才能确认的问题记为待验证。审查与用例生成共用 SDK 资料读取、模型接口和 Docker 执行能力。

## 构建和验证

在支持 Docker 的 Linux 或 WSL 2 终端执行下列命令，工作目录为本仓库根目录。Agent 镜像用于启动 Python CLI 和验证模型调用。MC SDK 构建镜像用于交叉编译 C 用例。

### 1. 构建 Agent 镜像

```bash
docker compose build agent
docker compose run --rm agent --help
docker compose run --rm --entrypoint python agent -m pip check
```

`--help` 应显示 `llm-smoke`，`pip check` 应报告依赖一致。Compose 默认使用 DeepSeek 官方 API 和 `deepseek-flash`。以下命令在运行时读取 Key 并发送一条固定联通测试：

```bash
(
    read -r -s -p 'DeepSeek API Key: ' TESTCASE_LLM_API_KEY
    printf '\n'
    export TESTCASE_LLM_API_KEY

    docker compose run --rm agent llm-smoke
)
```

预期输出为 `TESTCASE_AGENT_OK`。使用 OpenAI 兼容的内网模型服务时，设置 `TESTCASE_LLM_PROVIDER=local`，将 `TESTCASE_LLM_BASE_URL` 指向实际服务地址，并将 `TESTCASE_LLM_MODEL` 设为服务返回的模型 ID。服务启用鉴权时，在运行时设置对应的 `TESTCASE_LLM_API_KEY`。

### 2. 准备 SDK 安装包和构建镜像

当前参考目标为 **MC Embedded Runtime SDK／Corstone SSE‑320 FVP（Cortex‑M85）**。准备 FVP 变体的 SDK 安装目录和 **Arm GNU Toolchain 13.3.Rel1（GCC 13.3.1）**。如果拿到的是 SDK 源码，按 SDK 自带的 README 使用 `MC_SDK_VARIANT=FVP` 构建并安装，取得安装前缀。目录中应包含 `include/`、`lib/cmake/MCEmbeddedRuntimeSdk/` 和 `share/mc-embedded-runtime-sdk/`。

```bash
export MC_SDK_PREFIX='/实际路径/install-fvp'
export MC_ARM_DIR='/实际路径/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi'

test -f "$MC_SDK_PREFIX/lib/cmake/MCEmbeddedRuntimeSdk/MCEmbeddedRuntimeSdkConfig.cmake"
test -x "$MC_ARM_DIR/bin/arm-none-eabi-gcc"
"$MC_ARM_DIR/bin/arm-none-eabi-gcc" --version

docker build -f docker/Dockerfile.mc-sdk-fvp \
    -t testcase-agent/mc-sdk-fvp:13.3.1 .
```

### 3. 编译一条参考用例

```bash
bash scripts/build_mc_sdk_case.sh \
    "$MC_SDK_PREFIX" \
    firmware/mc-sdk-fvp/cases/rt_init_null.c
```

示例用例检查 `mc_rt_init(NULL, &ctx)` 是否返回 `MC_RT_INVALID_ARGUMENT`，并确认 `ctx` 仍为空。脚本会打印 `Output directory`，每次构建使用独立目录。

| 产物 | 用途 |
| --- | --- |
| `testcase.axf` | SSE‑320 FVP 加载的 ARM 固件。 |
| `testcase.map` | 检查链接和内存布局。 |
| `case.c`、`sdk-build-info.txt` | 追溯本次编译的用例和 SDK 版本。 |
| `build.log`、`firmware.sha256` | 排查构建问题并校验固件。 |

在打印的目录里校验固件：

```bash
case_out='/替换为脚本打印的完整目录'
(cd "$case_out" && sha256sum -c firmware.sha256)
```

预期为 `testcase.axf: OK`。本机装有 SSE‑320 FVP 时，在 WSL 中加载同一份 AXF。下面的 `fvp_root` 指向实际 FVP 安装目录。

```bash
fvp_root='/实际路径/FVP_Corstone_SSE-320'

(
    set -o pipefail
    source "$fvp_root/scripts/runtime.sh"
    timeout --kill-after=10 120 \
        "$fvp_root/models/Linux64_GCC-9.3/FVP_Corstone_SSE-320" \
        -a "$case_out/testcase.axf" \
        -C mps4_board.subsystem.ethosu.num_macs=1024 \
        -C mps4_board.telnetterminal0.start_telnet=0 \
        -C mps4_board.uart0.out_file=- \
        -C mps4_board.uart0.shutdown_on_eot=1 \
        -C mps4_board.visualisation.disable-visualisation=1 \
        -C vis_hdlcd.disable_visualisation=1 \
        2>&1 | tee "$case_out/fvp.log"
)

grep -F 'TC_RT_INIT_NULL PASS expected=-1 actual=-1 ctx_null=1' "$case_out/fvp.log"
```

串口标记通过后，`fvp.log` 就是一份可与固件校验值关联的模拟器执行证据。

完整 V1 设计见 [Notion 设计文档](https://app.notion.com/p/4287391add99817eb0bde1348eddb3b2?pvs=204)。
