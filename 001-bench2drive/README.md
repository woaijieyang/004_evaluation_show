# CARLA / Bench2Drive 可视化模块

这是 E2E-AD-show 当前的 CARLA / Bench2Drive 实现，也提供其他 benchmark 可用的 SDK。**本模块不加载模型或权重，不替换官方 evaluator 的控制与评分。**

## 1. 专属使用手册

通用安装、Windows／macOS SSH 转发、VS Code 打开页面、下载与离线查看，统一见[根目录用户手册](../README.md#1-用户使用手册)。本节说明本模块的实际接入与功能使用。必填参数、配置分组和权责边界统一见[接入契约](docs/接入契约.md)。

**本次5880部署优先用 [launchers/template](../launchers/template/README.md)**：服务器SH已填真实安装目录，本机Windows／macOS脚本已预填连接参数；运行方式和以后换服务器的修改位置都在同一目录的短说明中。下面保留模块级手动命令和技术细节。

| 操作 | 本模块的位置 |
|---|---|
| 只看已有测评 | [启动并打开](#11-启动并打开已有记录) |
| 采集一组 B2D 测评 | [完整接入实例](#12-接入一组-bench2drive-测评) |
| 判断页面各部分含义 | [界面阅读顺序](#13-界面阅读顺序) |
| 更换配置、端口、画质、版本 | [配置实例](#2-配置文件与调整实例) |
| 多 GPU 合并、用户 adapter | [接入细节](#3-命令接入与多-gpu-任务) |
| 理解代码分工 | [模块职责](#4-模块职责与数据流) |
| 找到原始记录、MP4 或 ZIP | [存储与导出](#5-存储回放与导出) |
| 对接其他 benchmark | [SDK 与字段](#6-公开输出与通用-sdk) |
| 排查连接、缓存或运行问题 | [诊断与维护](#7-诊断与维护) |

### 1.1 启动并打开已有记录

在**Linux 服务器终端**中设置自己的安装目录和查看器 Python：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
CFG="$SHOW/config/default.json"
export E2E_SHOW_PYTHON=/absolute/path/to/viewer-env/bin/python

bash "$SHOW/b2d-show.sh" --config "$CFG" start
bash "$SHOW/b2d-show.sh" --config "$CFG" status
bash "$SHOW/b2d-show.sh" --config "$CFG" list
```

这里 `--config` 必须放在子命令 `start/status/list` **之前**。`CFG` 必须是已存在的 JSON 文件；首次部署按根目录手册创建它。

网页默认在服务器 `127.0.0.1:29530`；在本机按[Windows](../docs/manual-access.md#13-windows打开页面)、[macOS](../docs/manual-access.md#14-macos打开页面)或[VS Code](../docs/manual-access.md#15-通过-vs-code-remote-ssh-打开)步骤转发后打开。只查看旧记录不需要加载 CARLA、Agent 或模型。

### 1.2 接入一组 Bench2Drive 测评

假设你的模型工程已有能运行的 `/work/my-evaluation/worker0.sh`，内部使用原模型官方 evaluator 入口、权重和路线参数。下面的路径是**示例值，必须替换**，这个 worker 脚本不由本工具提供。

在服务器启用自己的模型环境，再执行：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
CFG="$SHOW/config/default.json"
export E2E_SHOW_PYTHON="$SHOW/.venv/bin/python"
export CARLA_ROOT=/absolute/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/absolute/path/to/Bench2Drive

# 检查本 profile 所指向的版本与代码入口。
bash "$SHOW/b2d-show.sh" --config "$CFG" doctor --profile bench2drive_0915

# -- 后保留原来能运行的完整命令；这里的5是整次任务的路线总数。
bash "$SHOW/b2d-show.sh" --config "$CFG" run \
  --profile bench2drive_0915 \
  --model MyPlanner --dataset Bench2Drive_val --count 5 \
  --kind evaluation --label '5类B2D场景' -- \
  bash /work/my-evaluation/worker0.sh
```

`run` 在需要时启动网页服务、登记 task/worker、启用当前子进程的采集与资源监控，然后原样执行 `--` 后命令。网页左侧选择这次任务，就能实时查看；任务结束后仍按同一 ID 加载历史。

如果原命令是 `bash official.sh a b c`，`--` 后必须完整保留 `bash official.sh a b c`，不能省去原参数。集群调度时包装真正执行 evaluator 的 worker，不能只包装立刻返回的 `sbatch` 提交命令。

### 1.3 界面阅读顺序

| 区域 | 读什么／怎样用 |
|---|---|
| 导航 | CARLA 道路、参考路线、实际行驶、本车与周围 actor；“跟随”“全路线”及缩放只改变显示 |
| 相机 | Agent 实际收到的记录；视角滑条选择 sensor，不改变动作时刻 |
| BEV | 已提供的俯视 RGB 与本车 GT 红框，不是网络内部 BEV feature；新任务独立采集，历史未采集时明确缺失 |
| 动作时间轴 | 按已记录动作序号定位；运行中可回看，再点“跟随实时”返回最新动作 |
| 车辆控制 | 原 Agent 返回的油门、刹车、转向、档位，以及实际车速 |
| 官方指标 | DS/RC/IS 和已有终态数量；部分结果写明统计范围 |
| 数据检查 | 按需展开资源、模型轨迹、事件、帧来源、语言；缺失字段不伪造 |
| 导出 | “保存离线包”针对整任务，“导出视频”针对当前已结束路线；都需生成后再下载 |

地图中的车辆、行人和信号灯是 CARLA GT。模型检测、anchor、规划或语言必须由用户显式发布，不能将 GT 称为模型识别。

倍速为 0.5、0.75、1、1.25、1.5、2、2.5、5。播放按仿真时间定位，显示慢时允许跳过展示帧；原始动作记录保留，暂停后可逐步检查。

## 2. 配置文件与调整实例

### 2.1 配置选择与解释器

| 项目 | 当前实现 |
|---|---|
| 配置模板 | [config/example.json](config/example.json) |
| 默认加载路径 | `config/default.json`；必须存在，不会因缺失自动改用 example |
| 指定配置 | `bash b2d-show.sh --config /absolute/path/my.json 子命令` |
| 查看器 Python | `E2E_SHOW_PYTHON`；未设置时使用当前 PATH 的 `python3` |
| 模型 Python | 用户原测评命令及其已启用的环境；工具不自动激活模型环境 |
| `workspace_root` | 允许写入的根目录；必须包含 storage_root |
| `storage_root` | 任务记录目录；相对路径基于模块目录解析 |
| profile 的路径 | `carla_root/benchmark_root` 支持 `${环境变量}` 展开，须在启动该命令的终端中设置 |

建议先复制已有配置为独立文件，然后仅修改所需字段。例如服务器已有 `config/default.json` 时：

```bash
# 如果 my-evaluation.local.json 已存在，直接编辑它，不覆盖。
if [ ! -f "$SHOW/config/my-evaluation.local.json" ]; then
  cp "$SHOW/config/default.json" "$SHOW/config/my-evaluation.local.json"
fi
CFG="$SHOW/config/my-evaluation.local.json"
bash "$SHOW/b2d-show.sh" --config "$CFG" status
```

下文 JSON 都是**需要合并到完整配置的字段片段**，不能拿片段覆盖整个文件。私有配置和机器路径不应提交到仓库。

### 2.2 端口：区分本机端口与服务器端口

**仅本机 29530 被占用：** 不改服务器，修改 SSH 中左侧端口即可：

```bash
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -L 127.0.0.1:29531:127.0.0.1:29530 your-user@your-server
```

此时浏览器打开 `http://127.0.0.1:29531/`。这一条在 PowerShell 也可写成一行执行，变量写法见根手册。

**服务器网页服务改到 29630：**

1. 使用改动前的配置执行 `bash "$SHOW/b2d-show.sh" --config "$CFG" stop`，只停自己的网页服务。
2. 编辑该完整配置中的字段：

```json
"service": {
  "host": "127.0.0.1",
  "port": 29630,
  "poll_ms": 1000
}
```

3. 用同一 `CFG` 执行 `start`、`status`。
4. 本机 SSH 改为 `-L 127.0.0.1:29530:127.0.0.1:29630`，浏览器仍开本机 `29530`。

服务只允许 loopback；不要改成 `0.0.0.0`。网页端口与 CARLA 的 RPC、stream、secondary、TM 端口是不同用途。改网页端口不负责调整模拟器端口。

### 2.3 采集画质与空间占用

例如新任务需要更多主相机细节，可调整完整配置中的：

```json
"image_hz": 8,
"max_camera_width": 1280,
"jpeg_quality": 90,
"bev_max_width": 1024,
"bev_jpeg_quality": 95,
"max_route_image_mb": 4096
```

这些字段都属于 `capture`。模板默认普通相机 4 Hz、宽度上限 640、JPEG 85，BEV 宽度上限 1024、JPEG 95。提高采集频率或宽度会增加编码、存储、传输负载；新配置用于之后创建的记录，不能恢复旧图已丢失的细节。

`max_route_image_mb` 是单路线图像预算；超过后停止继续写入图像并记录状态，不能把无图像当作新观测。队列丢帧和写入错误也保留在记录中。

专用于可视化的原始 BEV 相机可单独配置：

```json
"bev_camera": {
  "enabled": true,
  "sensor_id": "bev",
  "width": 1024,
  "height": 1024,
  "disable_blur": true
}
```

它也属于 `capture`，只作用于匹配的已有相机；独立模拟器相机由下面的`simulator_bev`管理。若相机参与模型输入，应先核验调整对测评的影响。仅去除模糊、保留曝光和 tone mapping；提高原始渲染分辨率会增加服务器负载。

### 2.4 缓存：数量、时长与保留

```json
"retention": {
  "keep_latest_tasks": 20,
  "ttl_hours": 48
}
```

这表示始终保护最近 **20 次完整任务**，其余任务结束 **48 小时**后可清理图像、视频和离线包。默认是 10 次／12 小时。`ttl_hours: null` 表示不按时间过期。

网页左侧“存储与保留”→“缓存设置”可以改同样策略，保存后生效。运行中、导出中及手动保留的任务受保护；遥测、官方结果和资源记录保留。网页服务周期性执行策略，命令行清理见第 7 节。

### 2.5 视频默认布局

```json
"video": {
  "main_sensor": "CAM_FRONT",
  "bev_sensor": "bev",
  "include_other_cameras": false,
  "include_world_map": true,
  "include_model_prediction": false,
  "include_controls": true
}
```

将 `main_sensor/bev_sensor` 改为你的输入实际使用的 sensor ID。默认主图＋BEV并列；以上示例额外带导航。导出弹窗可为当前视频选择附加视图。缺少 BEV 或预测时不会生成模型数据冒充。

### 2.6 切换 benchmark 或 CARLA 版本

`--profile` 选择完整配置的 `profiles` 条目，不只是页面标题。每个条目包含 simulator、版本、安装路径、benchmark 路径、integration 和兼容版本。

- **Bench2Drive 及兼容 fork：** 指向真实 benchmark 根目录，使用 `integration: "leaderboard_b2d"`，先跑 `doctor` 检查实际类与方法。不同 fork 的超时、路线和评分规则可能不同，结果必须保留版本来源。
- **Bench2Drive-VL：** 仍需核对其实际生命周期；可选 `vl_hooks` 的模块／类／方法必须对应所用版本，不能只改 `benchmark` 字符串。
- **其他 benchmark：** 优先使用下方 SDK profile，由用户工程调用第 6 节接口。
- **CARLA 1.0：** 与 0.9.15 的模型／客户端环境分开；修改版本字符串不能使旧 B2D 或旧 Agent 自动兼容。

在 `profiles` 中新增 SDK 条目的例子：

```json
"my_benchmark_sdk": {
  "simulator": "CARLA",
  "carla_version": "0.9.15",
  "carla_root": "${CARLA_ROOT}",
  "benchmark": "MyBenchmark",
  "benchmark_version": "填写实际commit或release",
  "benchmark_root": "",
  "integration": "sdk",
  "supported_carla_versions": ["0.9.15"],
  "scope_engine_cleanup": false,
  "engine_extra_args": []
}
```

之后使用 `--profile my_benchmark_sdk` 包装实际用户命令，并由用户代码发布数据。SDK 接入不自动生成地图或相机。

采集与 profile 以任务配置快照保存。测评中不要修改官方终止规则或同一 task 的模型、数据、版本身份；新实验应新建 task。

### 2.7 独立模拟器BEV与公开接口

新任务默认复用已有模拟器俯视RGB，若没有，则由`b2d_show/simulator.py`建立专用旁路相机。它不进入模型输入，不依赖模型是否声明BEV，不修改仿真tick或同步模式；路线结束只清理本次创建的相机。配置清单、默认值和SDK权责见[接入契约](docs/接入契约.md#2-配置分组各改各的)。旧任务未采集的RGB不能回补。

## 3. 命令接入与多 GPU 任务

### 3.1 命令边界

```text
bash b2d-show.sh --config 配置文件 run [可视化参数] -- 原官方命令及其全部参数
                └─全局参数              └─子命令参数  └─保持原入口
```

| 参数 | 含义 |
|---|---|
| `--model / --dataset` | 用户登记的显示与搜索标签，不负责加载模型或数据 |
| `--count` | 整次任务计划路线数 |
| `--kind test/evaluation` | 调试测试／正式测评 |
| `--task-id` | 整个任务的共享身份 |
| `--worker-id` | 任务内唯一的执行来源 |
| `--adapter` | 工具目录之外的用户字段转换文件 |
| `--timeout-seconds` | 仅限用户主动设置的诊断截断；默认 0，不为正式路线添加时长上限 |

任务名按 **SGT时间－模型－数据名称－计划数量** 生成；同秒重名才附加短后缀。GPU 不是任务身份。

### 3.2 两个 GPU 属于同一任务的例子

服务器先建立一次任务：

```bash
TASK_ID=$(bash "$SHOW/b2d-show.sh" --config "$CFG" new-task \
  --profile bench2drive_0915 \
  --model MyPlanner --dataset Bench2Drive_val --count 10 --kind evaluation)
printf '%s\n' "$TASK_ID"
```

将输出的完整 ID 传给两个 worker。下列命令分别在已准备好模型环境和各自模拟器端口的终端／调度器中执行；两份脚本内部决定不同 GPU、路线分片和 CARLA 端口：

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" run \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 10 --kind evaluation \
  --task-id "$TASK_ID" --worker-id part0_gpu0 -- \
  bash /work/my-evaluation/worker0.sh
```

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" run \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 10 --kind evaluation \
  --task-id "$TASK_ID" --worker-id part1_gpu3 -- \
  bash /work/my-evaluation/worker1.sh
```

不同终端需要各自设置 `SHOW/CFG/E2E_SHOW_PYTHON/TASK_ID`，不是执行第一条后再等待第二条自动并行。第二个终端的 `TASK_ID` 应填刚才同一输出值，不要再次调用 `new-task`。

同一 task 的模型、数据、计划数量与版本身份必须一致，资源与日志按 worker 区分；网页按同一完整任务搜索和加载。

### 3.3 官方观测链

```text
官方 evaluator
├── _setup_simulation                # 核对服务端版本，限定自有引擎清理
├── _load_and_run_scenario           # 每条路线开始/结束独立记录
├── ScenarioManager.load_scenario   # 获取真实地图、参考路线、ego、相机规格
├── AutonomousAgent.__call__         # 原样执行 Agent，记录返回控制与耗时
│   ├── SensorInterface.get_data    # 实际观测与 sensor frame
│   └── 用户显式输出接口            # 可选；不参与控制决策
└── _register_statistics            # 保存官方评分与违规终态
```

DS、RC、IS 来自官方 `score_composed/score_route/score_penalty`；实时进度来自 `RouteCompletionTest.actual_value`。进程退出、路线终态、到达终点与无违规是不同信息。碰撞、红灯、blocked、超时等结果如实保留。

## 4. 模块职责与数据流

```text
001-bench2drive/
├── b2d-show.sh                         # 定位模块目录和查看器Python，转入CLI
├── b2d_show/
│   ├── cli.py                         # 命令、task/worker生命周期、子进程与维护
│   ├── common.py                      # 配置/写入边界/身份/锁/原子JSON/保留策略
│   ├── integration.py                 # 可配置的官方生命周期与sensor/control观测
│   ├── sdk.py                         # 用户主动发布预测、VL和其他benchmark帧
│   ├── simulator.py                   # 独立模拟器俯视RGB相机与自有生命周期
│   ├── storage.py                     # 有界异步队列与SQLite/JSONL/JPEG持久化
│   ├── presentation.py                # 既有BEV相机GT投影、红框与展示副本缓存
│   ├── server.py                      # 搜索、任务/路线/动作/资源API及静态服务
│   └── video.py                       # 完整MP4、整任务ZIP与界面资源指纹
├── bootstrap/sitecustomize.py          # 仅包装的当前测评子进程启用观测
├── web/
│   ├── index.html                     # 画面、控件、折叠检查器与弹窗结构
│   ├── style.css                      # 视觉层级、布局、按钮状态和响应式规则
│   ├── app.js                         # 任务/协议/回放时钟/交互/导出
│   └── scene.js                       # 相机选择、BEV、导航、轨迹和控制图表
├── GPU-CPU-usage-record/
│   ├── monitor.py                     # 独立采样进程树CPU/RSS与GPU历史
│   ├── panel.js / panel.css            # worker/GPU选择、资源图表与进程表
│   └── README.md                      # 指标定义和独立启动方法
├── config/example.json                # 通用模板，不包含具体模型加载逻辑
├── examples/user_adapter.py            # 显式hook示例，默认HOOKS为空
├── tests/                             # 协议、导出、资源与前端逻辑回归
└── docs/                              # 接口、设计参考、验收证据及限制
```

数据顺序是：**官方命令／用户 SDK → 帧观测与公开输出 → 持久记录 → HTTP 或离线清单 → 界面与视频**。资源模块按 worker 自身进程树独立采样，不在浏览器运行 GPU 模型。

`app.js` 负责状态与交互，`scene.js` 通过 `SceneViews.create({state, $, assetUrl, value})` 接收标准数据负责绘图；模型名不参与加载器分派。详细字段见[界面与通用接口](docs/界面与通用接口.md)。

## 5. 存储、回放与导出

```text
runs/<时间-模型-数据-数量>/
├── run.json / resolved_config.json      # 任务身份和配置快照
├── workers/<worker-id>/
│   ├── worker.json / evaluation.log     # 命令、进程身份、退出状态和实际日志
│   └── GPU-CPU-usage-record/
│       ├── samples.jsonl               # 完整资源历史
│       └── latest.json
├── routes/<route-id>/
│   ├── route.json / map.json / result.json
│   ├── frames.sqlite3 / telemetry.jsonl # 动作、源帧和控制记录
│   ├── images/                         # 实际RGB；不覆盖原图
│   └── video/replay.mp4 / export.json
└── exports/task-replay.zip              # 整任务离线回放包
```

动作序号为 `seq+1`；动作、CARLA frame、sensor frame 是不同编号。图像采样低于动作频率时保留旧图的实际来源，不称作新观测。

网页导出操作和 Windows/macOS 解压方法见[用户手册](../README.md#13-回放与保存)。视频默认主图＋BEV，ZIP 保留路线选择与动作回放；两者都需要从网页再下载到本机，服务器生成不等于浏览器已经保存。整任务 ZIP 要等全部 worker 结束后才能封存；某条路线的 MP4 在该路线结束后可导出。

**命令行导出某条已结束路线：**

```bash
# 先 list 获取 task-id；route-id 从该任务 routes 子目录或页面帧来源中查看。
bash "$SHOW/b2d-show.sh" --config "$CFG" list
TASK_ID="替换为实际task-id"
ROUTE_ID="替换为实际route-id"
bash "$SHOW/b2d-show.sh" --config "$CFG" export "$TASK_ID" "$ROUTE_ID"
```

结果打印 `status: ready` 表示生成完成；MP4 位于上面的 `routes/<route-id>/video/replay.mp4`。**它仍在服务器，尚未下载到本机。** 整任务 ZIP 使用网页“保存离线包”，当前 CLI 没有独立 `archive` 子命令。

BEV 红框共用 [presentation.py](b2d_show/presentation.py) 的投影逻辑：`q=Rᵀ(p−t)`，前向深度为 `q_x`；`f=W/[2tan(FOV/2)]`，`u=f·q_y/q_x+W/2`，`v=−f·q_z/q_x+H/2`。有本车 GT box 时投影局部顶点；旧记录缺尺寸时只显示标注为 POSITION 的 GT 定位框，不猜车型尺寸。网页、MP4 和离线包共用该逻辑，原始 JPEG 保留。

## 6. 公开输出与通用 SDK

### 6.1 预测发布与用户 adapter

在用户工程真实推理返回后发布，不重复调用模型：

```python
from b2d_show.sdk import publish_prediction

publish_prediction({
    "source": "MyPlanner",
    "coordinates": "vehicle_local_x_forward_y_right",
    "world_transform_verified": False,
    "paths": [{
        "name": "selected",
        "points": waypoints.detach().cpu().tolist(),
    }],
})
```

`waypoints` 为已选中的当前样本和 mode，shape `(T,2)` 或 `(T,3)`，T 是轨迹点数；若原输出为 `(B,T,2)`，用户先选择当前 batch 样本。单位、轴向和原点由发布者明确，未验证 world 转换时不与世界路线混画。

接口复制独立 JSON 快照，拒绝 NaN 与超过 2 MiB 的单步数据。可以保存 detections、anchors 等附加 JSON 字段，但当前界面没有为全部自定义字段提供通用绘制器，不能将“已记录”说成“已展示”。

不改模型文件时，用外部 adapter 显式填写真实 module/class/method/extract，启动时在 `--` 前加：

```text
--adapter /work/my-evaluation/my_adapter.py
```

模板见 [examples/user_adapter.py](examples/user_adapter.py)，默认 `HOOKS=[]`。模型加载、权重、Tensor batch/mode 选择和字段转换始终保留在用户工程；`kind=navigation` 的提取结果进入 `frame.navigation`。

### 6.2 其他 benchmark 的帧发布

用 `integration=sdk` 的 profile 包装用户命令，在该子进程内执行：

```python
from b2d_show.sdk import EvaluationRecorder

recorder = EvaluationRecorder()
recorder.start_route({
    "route_index": episode_id,
    "route_name": episode_name,
}, map_data)
recorder.record({
    "carla_frame": simulator_frame,
    "sim_time": simulation_seconds,
    "pose": {"xyz": [x, y, z], "yaw": yaw_degrees},
    "control": {"throttle": throttle, "brake": brake, "steer": steer},
    "prediction": public_prediction,
}, images={"CAM_FRONT": (sensor_frame, rgb_array)})
recorder.end_route({"official_result": official_result})
```

这里所有变量来自用户真实流程；示例展示数据契约，不是独立运行模型的脚本。

| 输入 | 数据结构／shape | 含义 |
|---|---|---|
| `rgb_array` | `numpy.ndarray[uint8]`，`(H,W,3)` | RGB 图像，H/W 是高/宽，3 是颜色通道 |
| `images` | `dict[sensor_id → (int, ndarray)]` | sensor ID、源帧号与真实图像 |
| `pose.xyz` | `list[float]`，`(3,)` | CARLA world 米制位置；x/y 水平、z 向上 |
| `pose.yaw` | `float` | 角度，单位度 |
| `control` | `dict` | 原 Agent 返回的实际控制 |
| `carla_frame / sim_time` | `int / float` | 真实 simulator 帧号／仿真秒 |
| `prediction.paths[].points` | `list[list[number]]`，`(T,2)` 或 `(T,3)` | 用户已选中的公开轨迹 |
| `official_result` | `dict` | 使用者从真实 benchmark 得到的官方终态与指标 |

缺失信息不要伪造。地图、actor、信号灯、GT box 等可选字段见[接口说明](docs/界面与通用接口.md)。

## 7. 诊断与维护

### 7.1 连接和服务检查

**服务器 Linux：**

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" status
curl --noproxy '*' http://127.0.0.1:29530/api/health
tail -n 80 "$SHOW/state/server_29530.log"
```

若服务器配置改过端口，这两处 `29530` 都要同步修改。

**Windows 本机 PowerShell：** 转发已建立后可检查：

```powershell
curl.exe --noproxy "*" http://127.0.0.1:29530/api/health
```

**macOS 本机 Terminal：**

```bash
curl --noproxy '*' http://127.0.0.1:29530/api/health
```

健康响应应包含 `"service": "E2E-AD-show"`。服务器正常、本机不通，优先核对 SSH 隧道、其左侧本地端口，以及浏览器地址。不要为诊断而修改全局代理；以上请求仅显式绕过本次 localhost 请求的代理。

### 7.2 资源记录与指标解释

独立使用方式见 [GPU-CPU-usage-record/README.md](GPU-CPU-usage-record/README.md)。默认每 2 秒采样 worker 进程树 CPU/RSS，GPU 查询后台执行并保留实际采样时间。

CPU 单核满载为 100%，多核可超过 100%；RSS 之和可能重复计共享页。整卡负载包含其他用户；本 worker 显存依据自身进程树 PID 统计。缺失或超时显示未知，不伪装为零。

### 7.3 缓存、停止与数据保护

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" cleanup          # 先预览策略候选
bash "$SHOW/b2d-show.sh" --config "$CFG" cleanup --apply  # 确认当前策略后执行
bash "$SHOW/b2d-show.sh" --config "$CFG" stop             # 只停网页，不停模型
```

`cleanup` 无 `--apply` 不执行删除；网页运行时仍有独立的周期策略。要长期保留回放，应在页面“保留本次任务”，或调整策略，而不只依赖一次预览。清理后只有遥测／结果而没有图片时，无法重新导出完整视觉回放。

## 8. 验证范围与进一步阅读

- [验收状态](docs/验收状态.md)：协议检查、真实路线终态与驾驶成功分别报告。
- [界面与通用接口](docs/界面与通用接口.md)：前端职责和字段定义。
- [接口与扩展](docs/接口与扩展.md)：扩展接入信息。
- [图像采集验证](docs/图像采集验证/README.md)：真实曝光／采集边界。
- [根目录用户手册](../README.md#1-用户使用手册)：跨平台访问、页面操作、下载与本机离线查看。

Python／Node 协议回归不等于模型已实际完成官方路线。Windows/macOS 的命令与浏览器打开方式已提供；未执行的目标系统人工操作不宣称实测通过。
