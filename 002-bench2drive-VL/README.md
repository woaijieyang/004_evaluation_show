# Bench2Drive-VL Show

在 Bench2Drive-VL 的官方驾驶测评外增加观察与记录：**路线地图、Agent 实际相机、模拟器 GT BEV、控制输出、问答链和官方驾驶指标**同步回放。工具不加载模型、不生成答案，也不改变原 Agent 的控制。

[立即使用](#1-用户使用手册) · [接入官方测评](#2-在官方测评外加一层包装) · [公开接口](#3-调用方接口与数据责任) · [配置](#4-配置清单) · [文件结构](#5-模块结构)

## 1. 用户使用手册

### 1.1 5880：启动并在 Windows / macOS 查看

**服务器终端：**

```bash
bash /shareNFS_40/24_ZhangXin/E2E-AD-show/launchers/template/start_server_5880.sh vl
```

**Windows 本机：** 在 PowerShell 输入 `& `，拖入下载好的脚本，末尾加 ` vl`，回车：

```powershell
& .\open_show_windows.cmd vl
```

**macOS 本机：** 在 Terminal 输入 `bash `，拖入脚本，末尾加 ` vl`，回车：

```bash
bash ./open_show_macos.sh vl
```

本机脚本位于 [launchers/template](../launchers/template/README.md)，已填好 5880 示例。完成 SSH 认证后自动打开 **http://127.0.0.1:29540/**。转发窗口需保持打开。模型、CARLA 和缓存都在服务器；电脑只运行 SSH 与浏览器。直接双击 Windows 脚本默认打开普通 B2D 的 29530 页面，查看 VL 时按上述方式传入 `vl`。

换服务器只改模板开头的 SSH_TARGET / SSH_PORT / LOCAL_PORT / REMOTE_PORT；VL 页面服务器端口默认 29540。改本机端口不必改服务器。认证方式使用本机已有 SSH 配置，不向其他电脑复制密钥。

### 1.2 实时、回放与导出

1. 搜索并选择整次任务，再选路线。任务按“时间-模型-数据名称-计划数量”命名；同 task-id 的多 GPU worker 合并到同一任务。
2. 左边看路线与实际行驶；中间用滑条或相机选择器切换 Agent 的真实相机；右边看独立采集的模拟器俯视 RGB 和本车红框。
3. 运行中可拖动动作时间轴回看，也可“跟随实时”。播放速度可选 0.5、0.75、1、1.25、1.5、2、2.5、5 倍。
4. 展开问答区域查看本动作关联的完整问题链、回答、耗时和 GT 替代节点。benchmark frame 与 CARLA frame 分别保存，不能把相同数字当作同一时刻。
5. 路线结束后导出 MP4，默认主相机＋GT BEV 并列；可选择其他相机、地图与控制面板。整次任务结束后可导出 ZIP，完整解压后打开 index.html，离线选择路线和拖动回放。

**图像来源要分清：** 中间相机按模型自身的 sensors 配置开放实际已记录视角，不预设固定相机数量；右侧 GT BEV 是观察器额外采集的模拟器画面，不要求模型具有 BEV 相机。附加的模型预测只有调用方主动发布后才显示。历史没有采集的俯视 RGB 无法事后恢复。

侧栏容量首次显示“统计中”，完成后台扫描后显示最近一次统计值；刷新容量不会阻塞相机、路线或动作。每个服务最多一个扫描线程，15秒后允许刷新，扫描过程中保留上次值。

**评分要分清：** DS / RC / IS 读取官方驾驶结果。Q24 等 USE_GT 节点标为参考答案，不计为模型独立回答。VQA 语言评分需要调用方另行配置官方 judge；记录了问答并不表示语言评分已经执行。驾驶失败到达官方终态可以是一次完整执行，基础设施崩溃、0 帧或人工截断不能冒充完成。

### 1.3 画面不更新时

- 页面显示服务断开：先确认本机 SSH 转发窗口和服务器网页服务仍在运行；重新运行对应脚本。页面恢复后保留任务选择。
- 服务连通但动作不增长：查看运行阶段、最后更新时间和 GPU-CPU 记录。VLM 串行问答可能很慢，仿真会等待；这与网络断开不同。逐题阶段显示需要本次测评启动时已加载对应 adapter。
- 问答为空：该次调用方没有发布，或未使用框架 adapter；不会从私有 hidden state 猜测答案。
- BEV 为空：检查该次记录是否实际开启并成功采集 simulator_bev；不是所有历史任务都能补出画面。

## 2. 在官方测评外加一层包装

### 2.1 新服务器准备

克隆整个 E2E-AD-show，002 复用 001 的记录与导出核心；不能只复制 002 子目录。先按[公共安装说明](../docs/manual-access.md)安装轻量查看器环境，再准备**各自独立**的 CARLA / Bench2Drive-VL / 模型环境。

```bash
export SHOW=/absolute/path/to/E2E-AD-show/002-bench2drive-VL
export B2DVL_ROOT=/absolute/path/to/Bench2Drive-VL
export CARLA_ROOT=/absolute/path/to/CARLA_0.9.15
export E2E_SHOW_PYTHON=/absolute/path/to/viewer-env/bin/python
cp "$SHOW/config/example.json" "$SHOW/config/default.json"
```

编辑 default.json 的 workspace_root 为允许写入的绝对根目录，storage_root 为任务缓存目录；填写 profile 中的 benchmark_version 为实际 checkout commit。当前 b2dvl_0915 profile 对应部署中使用的官方 local evaluator 入口。更换框架 checkout 时先检查 entry_points，再运行：

```bash
bash "$SHOW/b2dvl-show.sh" doctor --profile b2dvl_0915
bash "$SHOW/b2dvl-show.sh" start
```

`doctor` 检查依赖、版本声明和入口文件，不能代替真实模型推理或完整路线测评。

### 2.2 官方模型服务与官方测评命令

以下使用官方 web_interact_app.py 与 run_evaluation.sh。模型加载仍由官方框架负责；VLM_CONFIG 是**调用方的模型配置**，不放入查看器 config。先在模型环境启动：

```bash
cd "$B2DVL_ROOT"
python B2DVL_Adapter/web_interact_app.py --config "$VLM_CONFIG"
```

然后在原测评环境中，保留原脚本参数，仅加观察包装：

```bash
export MINIMAL=0
unset EARLY_STOP
bash "$SHOW/b2dvl-show.sh" run \
  --profile b2dvl_0915 --model MyVLM \
  --dataset Bench2Drive220 --count 5 --kind evaluation \
  --simulator-gpu 0 -- \
  bash "$B2DVL_ROOT/leaderboard/scripts/run_evaluation.sh" \
    "$PORT" "$TM_PORT" 1 "$ROUTES" \
    "$B2DVL_ROOT/leaderboard/team_code/data_agent.py" . \
    "$CHECKPOINT_ENDPOINT" "$SAVE_PATH" null 0 "$VLM_CONFIG"
```

PORT、TM_PORT、ROUTES、CHECKPOINT_ENDPOINT、SAVE_PATH、VLM_CONFIG 仍是原官方脚本所需参数，由自己的测评脚本设置。示例中的 GPU 0 是渲染卡；模型卡由模型服务自己的 CUDA_VISIBLE_DEVICES / GPU_ID 决定。不要仅包装立即返回的队列提交器，应包装真正运行 evaluator 的 worker。

本次 5880 的一组实际参数是：CARLA RPC 40210、TM 41210、VLM HTTP 39640、模型物理 GPU 1、渲染物理 GPU 6。路线使用原文件无改抽取的 3086、3936、17752、18252、2286。参数属于实验调用方，不硬编码进查看器。

查看器配置路径可用 `--config /path/show.json`，必须写在子命令前。`--` 后的命令原样交给调用方执行；NN 权重和 Python 解释器不由查看器猜测。

### 2.3 多 GPU 同一任务

先创建整次任务身份，所有 worker 共用：

```bash
TASK=$(bash "$SHOW/b2dvl-show.sh" new-task --profile b2dvl_0915 \
  --model MyVLM --dataset Bench2Drive220 --count 5 --kind evaluation)
bash "$SHOW/b2dvl-show.sh" run --profile b2dvl_0915 \
  --model MyVLM --dataset Bench2Drive220 --count 5 --kind evaluation \
  --task-id "$TASK" --worker-id worker_gpu6 --simulator-gpu 6 -- \
  bash /absolute/path/to/official_worker.sh
```

其他 worker 使用同一个 TASK 和相同模型/数据/profile/计划总数，换 worker-id、路由子集及端口。count 始终是整次任务的总路线数，不是每个 GPU 的数量。每个 worker 的官方输出路径也必须不同，避免覆盖原生结果。

## 3. 调用方接口与数据责任

| 接口/配置 | 由谁提供 | 接收什么 | 不负责什么 |
|---|---|---|---|
| profile / entry_points | 框架集成人员 | 模拟器版本、框架路径、生命周期入口 | 不加载 NN |
| run 后的官方命令 | 模型测评脚本 | 原环境、权重、传感器、路线和控制 | 查看器不选择模型或驾驶动作 |
| b2dvl_adapter.py | 本模块框架 adapter | 官方 InferenceWorker 公开问题/回答/拓扑 | 不重跑模型，不替换答案 |
| publish_vl | 自定义调用方，可选 | 公开语言、决策、gate 和来源时钟 | 不接收计算图/hidden state |
| publish_prediction | 自定义调用方，可选 | 带坐标系说明的轨迹、检测等 JSON | 不猜测坐标变换或模型结构 |
| publish_status | 自定义调用方，可选 | 当前阶段、状态、qid 和来源帧号 | 不改变仿真推进 |
| attach_public_outputs | 历史日志的生成方，可选 | 已核验的控制seq、公开输出、源文件SHA及对齐依据 | 不推断时钟，不改原始记录或评分 |
| register_cache_directory | 原生输出生成方，可选 | 本任务内、仅含媒体的派生目录 | 不接管数据集、权重、GT/QA 混合目录 |

自动接入使用 profile.capture_adapter；自定义模型公开输出通过 `run --adapter /path/user_adapter.py` 叠加。该文件只做结果提取，模型加载保留在模型仓库。协议细节见[公共 SDK 契约](../001-bench2drive/docs/接入契约.md)。

```python
from b2d_show.sdk import publish_vl, publish_status

publish_status('vlm_question', question_id=47, source_frame=120,
               clock_domain='benchmark_frame')
# 仅在真实推理返回后调用；answer 来自原模型，不填构造答案。
publish_vl(source='my_agent.actual_forward', question_id=47,
           answer=answer, source_frame=120,
           clock_domain='benchmark_frame', latency_ms=elapsed_ms)
```

语言消息必须为有限 JSON，单条最多 2 MiB；逐 writer 事件文件默认 128 MiB。每个控制步引用最近一次真实决策，不重复复制整条问答历史。切换路线时清空上一条路线的关联。运行阶段只保留最新一个不超过 8 KiB 的状态文件。

历史日志经调用方核对后可用 attach_public_outputs 附加；数据单独存 public_outputs.sqlite3，页面标为“历史公开日志附件”。缺失日志或无法证明时钟对应时不补造。接口范围、幂等和回滚约定见[历史输出契约](../001-bench2drive/docs/接入契约.md#historical-public-outputs)。

## 4. 配置清单

### 4.1 查看器配置：config/default.json

| 区域 | 常用项 | 含义 |
|---|---|---|
| service | host / port / poll_ms | 默认 loopback:29540；SSH 转发访问 |
| capture | image_hz / max_camera_width / jpeg_quality | Agent 相机记录频率、宽度和压缩质量 |
| capture.simulator_bev | enabled / width / height / image_hz | 独立模拟器俯视 RGB；不是 NN 输入相机 |
| capture | queue_size / max_queue_mb / max_frame_mb | 有界采集队列和单帧上限 |
| capture | max_route_image_mb / max_vl_event_mb | 单路线图片、逐 writer 语言事件容量 |
| retention | keep_latest_tasks / ttl_hours / data_types / max_cache_gb | 整次任务保留数、时限、可清类型和容量 |
| resources | enabled / interval_seconds | worker 进程树 CPU/RSS 与 GPU 记录 |
| video | main_sensor / bev_sensor / include_* | 默认视频布局；也可页面自定义 |
| export_limits | process_rss_mb / archive_entries | 独立导出进程内存和离线包条目边界 |
| profiles | benchmark_root / carla_root / entry_points | 框架和模拟器接入；支持版本需实际验证 |

配置范围、坐标系、图像来源与 HTTP 边界复用[001 的详细契约](../001-bench2drive/docs/接入契约.md)。更改版本标签不会自动适配其他 CARLA API。

### 4.2 原生模型配置：调用方 VLM_CONFIG

MODEL_NAME / MODEL_PATH / GPU_ID / PORT、CHAIN、CONTROL_RATE、USE_ALL_CAMERAS、USE_BEV、USE_BASE64 等都属于 Bench2Drive-VL。查看器只观察，不替调用方改频率、减少节点或调整生成参数。同机共享路径可用官方 USE_BASE64=false；跨主机无共享路径用 base64。完整例子见[官方闭环教程](https://thinklab-sjtu.github.io/Bench2Drive-VL/docs/tutorial/closed-loop-inference/)。

输入条件也要核对 NO_PERC_INFO 和 CHAIN.USE_GT。官方默认 NO_PERC_INFO=false 时，prompt 可附加 DriveCommenter 的周围 actor 位置/速度等感知文字；USE_GT 节点直接采用参考答案。因此“选择相机输入”不能自动表述为无特权信息的 camera-only 实验，查看器不替调用方改变这些条件。

### 4.3 缓存清单与内存

默认保留最近 10 次整任务；其余任务结束 12 小时后清理允许的媒体。派生缓存超过 50 GiB 时，清理未受保护旧任务，目标回落至 40 GiB。运行中、导出中、固定任务受保护；官方结果、控制遥测与 QA 不当作图片缓存删除。页面可调整保留数量、时限、类型与容量。

原生框架可能在查看器 images 以外另存相机文件。这部分默认属于调用方；要纳入相同策略，生成结束后在 run 的上下文中显式注册**只含图像的 camera 目录**：

```python
import os
from pathlib import Path
from b2d_show.sdk import register_cache_directory

root = Path(os.environ['E2E_SHOW_RUN_DIR'])
for camera in (root/'benchmark_native'/'sensors').glob('*/*/camera'):
    register_cache_directory(camera.relative_to(root).as_posix(), kind='images')
```

仅当自己的 SAVE_PATH 确实放在上述位置时使用该示例。不能注册 benchmark_native 整目录，它通常同时包含结果、GT、问答和日志。注册目录必须在本任务内且无符号链接；清理前会再次检查内容类型。历史图片若已清理，评分与遥测仍可查看，但不能承诺完整图像回放。

采集队列默认 128 MiB，单帧 64 MiB；页面按窗口读取动作、离线最多缓存两个数据块，导出在服务器独立进程中流式生成。上限针对工具缓冲与导出，不是 CARLA、模型或整个浏览器的总内存承诺。

## 5. 模块结构

```text
E2E-AD-show/
├── 001-bench2drive/           # 公共记录、协议、模拟器采集、服务和导出核心
└── 002-bench2drive-VL/
    ├── b2dvl-show.sh         # VL 的独立命令入口
    ├── b2d_show/__init__.py  # 复用 001 核心，保持相同 SDK 和数据协议
    ├── b2dvl_adapter.py      # 官方问答生命周期与公开结果观察
    ├── config/example.json  # VL profile、端口和独立缓存配置
    ├── web/
    │   ├── index.html       # VL 页面与公共回放控件
    │   ├── vl.js            # 问答图、公开结果和最新阶段；按需读取
    │   └── vl.css           # VL 面板样式；基础页面样式复用 001
    └── README.md            # 本模块使用、配置与责任边界
```

执行顺序：官方 worker → 本模块框架 adapter / 公共生命周期观察器 → 有界记录队列 → 路线 SQLite 与媒体 → HTTP 按需读取 → 在线回放 / MP4 / 离线 ZIP。GPU-CPU-usage-record 在 001 的独立模块中采样，不读取模型参数。
