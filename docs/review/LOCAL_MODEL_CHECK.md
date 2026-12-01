# 查看本机是否已有 llama-server

Qwen 是模型；llama-server 是加载模型并提供 HTTP 接口的程序。工程中的 Python SDK 只是客户端，不会自动安装或启动模型服务。

## 当前部署与部署前检查

当前工作目录运行在 WSL2 Linux。部署前没有在 PATH、对应进程、运行中的 Docker 容器或有限目录搜索中发现模型服务。随后用户启动了 `testcase-llm-smoke` 容器；下载结束后已验证本地 Qwen3-0.6B 的真实推理。

当前地址：`http://127.0.0.1:8080/v1`；模型 ID：`review-smoke`。`/health` 返回 `{"status":"ok"}`，项目命令返回 `TESTCASE_AGENT_OK`。下方方法可用于后续检查其他机器或服务。

首次下载期间 `/health` 返回 `Loading model`／503，不表示服务连接失败。可用 `docker logs -f testcase-llm-smoke` 查看加载日志。当前版本实际下载缓存位于 `/root/.cache/huggingface`；此前示例中的旧缓存映射应在下次新建容器时改为 `-v testcase-llama-cache:/root/.cache/huggingface`。现有容器不必重建，停止再启动仍保留其文件层。

## 在 Windows PowerShell 检查

打开 Windows PowerShell，分别运行：

```powershell
Get-Command llama-server, llama-server.exe, ollama -ErrorAction SilentlyContinue
Get-Process -Name llama-server, ollama -ErrorAction SilentlyContinue
```

第一条查 PATH 中能否找到程序，第二条查是否正在运行。两条都无输出不代表整个电脑都未安装，解压在其他目录但未加入 PATH 的程序也会查不到。

若知道某个终端曾启动模型服务，查看该终端中的 `listening`、`port` 或 HTTP 地址。也可以在任务管理器“详细信息”中查找 `llama-server.exe`。

## 检查常见示例地址

以下 8080 只是常见示例，不是本次已经发现的地址。在服务运行的那一侧终端执行：

```powershell
curl.exe --max-time 3 http://127.0.0.1:8080/health
curl.exe --max-time 3 http://127.0.0.1:8080/v1/models
```

Linux／WSL 下将 `curl.exe` 换为 `curl`。

- `/health` 返回 `{"status":"ok"}`：服务已就绪。
- 返回模型加载中或 HTTP 503：服务存在，但模型还未就绪。
- `/v1/models` 返回的 `data[].id`：可填入工程的 `model_id`。
- 连接拒绝或超时：这个地址没有可达服务，不说明其他地址也没有。
- HTTP 401：服务可达，但需要鉴权；Key 在本机环境变量配置，不要发送到聊天。

端点行为以 [llama.cpp 官方服务文档](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) 为依据；具体端口和鉴权取决于启动参数。

若该地址成功，工程通常填写：

```text
base_url = http://127.0.0.1:8080/v1
model_id = /v1/models 返回的实际 id
```

Windows 成功、WSL 失败时，两者的 localhost 可达性需要单独确认；请保留两侧结果再定位监听地址与 WSL 网络配置。

## 如果确实还没有服务

先确认是否有其他同事提供的内网模型地址。需要自行部署时，先查看显卡／显存、系统内存和已有模型文件，再选择模型及量化版本。本轮没有自动下载权重，也没有安装或启动 llama-server。

在模型服务准备好之前，仍可按 [实现报告](IMPLEMENTATION.md#安装和最短运行路径) 运行 `--static-only`，验证完整的静态工具调用与报告流程。
