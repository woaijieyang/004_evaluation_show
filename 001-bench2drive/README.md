# CARLA / Bench2Drive 可视化模块

## 1. 使用手册

该模块将官方测评命令接入统一记录与回放服务。模型、权重、控制器和benchmark规则由使用者原工程负责；工具负责观测、记录、展示和导出。

**已有5880部署：** 使用[一键脚本](../launchers/template/README.md)。服务器SH已填实际路径；Windows/macOS脚本负责本机转发并打开浏览器。通用观看、回放和保存步骤见[根用户手册](../README.md#1-用户使用手册)。

**接入B2D：** 在服务器的模型环境中执行，替换实际路径和原官方命令：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
CFG="$SHOW/config/default.json"
export E2E_SHOW_PYTHON=/absolute/path/to/viewer-env/bin/python
export CARLA_ROOT=/absolute/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/absolute/path/to/Bench2Drive

bash "$SHOW/b2d-show.sh" --config "$CFG" doctor --profile bench2drive_0915
bash "$SHOW/b2d-show.sh" --config "$CFG" run \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 5 --kind evaluation -- \
  bash /work/my-evaluation/official_worker.sh
```

`--config`必须在子命令前；`--`后保留原脚本及全部参数。请包装实际运行evaluator的worker，不只包装立即返回的调度提交命令。`doctor`检查依赖、版本配置和所需代码入口，实际推理仍由原官方命令执行。

只启动网页或查看已有记录：

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" start
bash "$SHOW/b2d-show.sh" --config "$CFG" status
bash "$SHOW/b2d-show.sh" --config "$CFG" list
```

未部署服务器时，按[手动安装](../docs/manual-access.md)创建查看器环境和完整配置。默认配置路径是`config/default.json`，文件必须存在。

## 2. 文件架构与职责

```text
001-bench2drive/
├── b2d-show.sh                    # 统一命令入口；选择查看器Python
├── b2d_show/
│   ├── cli.py                    # 启动/包装命令、worker进程、资源采样与维护
│   ├── common.py                 # 配置、目录边界、任务身份、锁和原子元数据
│   ├── sdk.py                    # 公开SDK入口；可选预测/VL发布
│   ├── integration.py            # B2D生命周期接入；保留原Agent与官方结果
│   ├── storage.py                # 帧校验、路线生命周期、队列/SQLite与任务查询
│   ├── simulator.py              # 相机角色/方向、独立俯视RGB、GT投影和展示图
│   ├── presentation.py           # GT展示接口导出；实际实现统一在simulator
│   ├── server.py                 # HTTP路由、请求边界和导出任务调度
│   └── video.py                  # 从记录生成MP4及整任务离线包
├── bootstrap/sitecustomize.py     # 仅被包装子进程启用接入
├── web/
│   ├── app.js                    # 任务选择、协议、播放时钟、请求恢复与交互
│   ├── scene.js                  # 消费相机描述；渲染三栏画面和图表
│   ├── index.html                # 页面结构与控件
│   └── style.css                 # 统一样式、布局与响应式规则
├── GPU-CPU-usage-record/          # 独立资源模块：采样、历史读取和面板
├── config/example.json           # 服务端完整配置模板
├── examples/user_adapter.py      # 可选输出提取示例，默认不拦截模型
├── tests/                        # 记录契约、任务、隔离、观测、导出与前端回归
└── docs/
    ├── 接入契约.md                # 公开参数、SDK/HTTP及帧数据结构
    ├── 架构与数据流.md            # 按执行顺序定位模块和函数
    └── archive/                  # 归档证据，与当前操作说明分开
```

**公开入口保持集中：** 测评脚本调用`b2d-show.sh run`；需要主动发布数据时使用`b2d_show.sdk`。底层记录生命周期和查询在`storage.py`，HTTP层只处理请求；相机分类、GT几何和展示在`simulator.py`。资源采样维持独立模块。

完整调用关系见[架构与数据流](docs/架构与数据流.md)，调用参数与输入输出见[接入契约](docs/接入契约.md)。

## 3. 配置清单

配置使用[example.json](config/example.json)作为完整模板，复制为本机配置后修改。JSON示例中的片段应合并进完整文件。SSH参数只在本机启动脚本中设置；模型参数只在原模型配置与官方命令中设置。

| 配置组 | 作用 | 设置位置 |
|---|---|---|
| `workspace_root / storage_root` | 写入边界、整任务存储 | 服务端配置顶层 |
| `service` | loopback地址、网页端口、轮询间隔 | 服务端网页；与CARLA RPC/TM端口分开 |
| `profiles.<name>` | simulator/benchmark版本、安装路径、接入方式 | 通过`--profile`选择 |
| `capture` | 图像采样、画质、队列和单路线预算 | 记录器 |
| `capture.simulator_bev` | 独立模拟器俯视RGB规格 | 模拟器观测 |
| `capture.bev_camera` | 已声明的专用可视化相机参数调整 | 仅匹配的已有相机 |
| `resources` | 是否监控、采样间隔 | 独立资源模块 |
| `retention` | 最近任务数量、缓存过期时间 | 按完整任务保留 |
| `video` | 主相机、BEV及附加视图 | 导出默认布局 |

### 3.1 配置路径与环境

```bash
bash "$SHOW/b2d-show.sh" --config /absolute/path/my.local.json start
```

相对`storage_root`以模块目录为基准；它必须位于`workspace_root`内。profile中的`${CARLA_ROOT}`、`${BENCH2DRIVE_ROOT}`会在当前命令环境中展开，需要在该服务器终端设置。

`E2E_SHOW_PYTHON`选择查看器Python，未设置则使用PATH中的`python3`。模型环境由原命令负责。

### 3.2 独立BEV与采集参数

`capture.simulator_bev`的默认值：

```json
{"enabled": true, "width": 1024, "height": 1024, "height_m": 50, "fov": 70, "image_hz": 4}
```

优先复用已有模拟器俯视RGB；没有时创建记录器专用相机。该相机不进入Agent输入、不额外tick、不修改world同步设置，结束时只清理自己的相机。RGB源帧号与时刻会保留，GT框使用相机外参与ego局部box投影。

普通相机模板为4 Hz、宽度上限640、JPEG 85；BEV缓存宽度1024、JPEG 95。提高频率、渲染尺寸或编码质量会增加开销。单路线图像预算默认为2048 MiB，达到预算后停止增加图片并记录状态。

相机选择器保留原始 sensor ID，并优先按实际外参 yaw 标注 FRONT / LEFT 等方向；缺少外参时才按常见 ID 识别，否则显示“方向未标注”。SDK 调用方应提供真实相机规格，字段与坐标约定见[帧、图像与坐标](docs/接入契约.md#6-帧图像与坐标)。

`capture.bev_camera`只用于明确专供可视化的已有相机，不应借此调整模型输入。没有采集的俯视RGB无法回放。

### 3.3 缓存、内存和视频导出

页面“缓存设置”对应以下完整 `retention` 子项；也可直接编辑配置文件：

```json
"retention": {
  "keep_latest_tasks": 10,
  "ttl_hours": 12,
  "data_types": ["images", "video", "archive"],
  "max_cache_gb": 50
}
```

| 设置 | 含义与调整例子 |
|---|---|
| `keep_latest_tasks` | 按完整任务计数，0–100000；多GPU不重复占名额。例如20次填20 |
| `ttl_hours` | 非保护任务结束后的保留小时，默认12；48表示两天，`null`关闭时间过期 |
| `data_types` | 允许清理的派生产物：`images`含Agent RGB和模拟器BEV，`video`为MP4，`archive`为ZIP；例如只填`["video","archive"]`保留所有源图；空列表关闭自动清理 |
| `max_cache_gb` | 派生缓存容量阈值，单位GiB，默认50；1–100000或`null`关闭。超额时从旧到新清理非保护任务，目标回落到阈值的80%，可提前于TTL执行 |

最近N次、运行中、正在导出及手动保留的任务受保护。清理只作用于选中的类型，官方结果、动作数据库、控制遥测和CPU/GPU原始采样保留。只清MP4不会把图像标成过期；只有ZIP的任务也计入最近任务保护。每60秒自动检查；`cleanup`命令可预览，`cleanup --apply`执行。受保护任务或未勾选类型造成超额时，回执会有 `over_budget: true`，应减小保留数、解除不再需要的固定任务或调整允许清理的类型。

**RAM与磁盘是两套边界。** TTL负责磁盘保留，不负责释放浏览器内存。工具的数据缓冲采用以下限制：

| 环节 | 默认边界 | 到达边界的行为 |
|---|---|---|
| 采集队列 | `capture.queue_size: 24`，`max_queue_mb: 128` | 条数或字节任一满即返回`False`并记录drop；字节统计包含正在编码的帧 |
| 单帧 | `capture.max_frame_mb: 64`；JSON最多2 MiB；最多`max_cameras+1`路图像 | 超预算不排队；非法结构明确报错。图像在复制入队前缩放，队列不保留完整8K副本 |
| 可调范围 | 队列8–512 MiB；单帧1–128 MiB且不超过队列 | 在`capture`中调整，只影响新任务，不改模型预处理 |
| 在线回放 | 2,000条动作摘要＋当前完整帧；轨迹最多5,001个真实采样点 | 跨区间按需读取，旧窗口直接替换；总动作数和时长仍来自完整路线 |
| 离线回放 | 每块最多250动作、还原问答与附件后的动作JSON约4 MiB；最多两个块、一个路线元数据 | 切换后移除旧引用和script元素；完整动作仍保存在ZIP中 |
| 相机与画布 | 主图/BEV各一个解码槽；画布pixel ratio最高2 | 取消过时图像加载；关闭视频弹窗后卸载视频源 |
| VL事件展示 | 最近100条且总量最多2 MiB | 全量JSONL保留，ZIP另附原始文件；主画面不等待辅助事件查询 |
| 资源曲线 | 当前worker最多180个样本，其他worker最近1个 | 历史按当前动作时间读取；原始记录不删 |
| HTTP与导出 | 最多16个连接；页面最多32个在途GET；导出单worker，最多8项任务排队 | 满时503/429，稍后重试；下载按256 KiB流式传输，在线图像不要求浏览器长期HTTP缓存 |
| 导出RSS保护 | `export_limits.process_rss_mb: 512`（256–4096 MiB） | Linux上周期检查查看器及本次ffmpeg；超额先清理工具展示缓存，仍超额则终止本次派生导出并移除partial，保留原始记录及已有正式文件 |
| MP4 | SQLite游标、当前/下一动作和每路最近图像 | 随时间逐帧编码，不一次载入整条路线，不截取片段 |
| 离线ZIP | 流式写入分块；默认最多100,000个文件项（`export_limits.archive_entries`可在1,000–200,000内调整） | 达上限明确失败并移除partial包，不把截断包标成完整 |

例如内存较紧张的服务器可设 `"queue_size": 8, "max_queue_mb": 32, "max_frame_mb": 16`。并行K个测评进程各有一个队列，预算约为K×队列上限，另加瞬时缩放、编码和Python运行开销。`route.json`记录 `peak_pending_bytes`、`pending_bytes`、drop和writer错误，便于核对。

SDK 的 `frame` 只接收最多2 MiB的有限JSON，不会代为展开Tensor或NumPy特征；RGB仅通过独立`images`参数传入。模型侧应先选择需要展示的样本/轨迹，再转换少量公开坐标，避免把整块特征或相机数组塞进动作JSON。

导出RSS保护是应用层周期检查，检查间隔内的短暂峰值、Python内存分配器和操作系统回收时机不受硬限制；不使用OOM强杀。其余限制约束工具持有的数据，不是浏览器进程、操作系统文件缓存、模型或CARLA的总RSS硬上限。Python与浏览器在引用释放后自行回收；工具不清空系统page cache、不调用模型的GPU缓存清理，也不干扰其他用户进程。遥测/评分等保留数据会持续占磁盘，容量策略只统计可清理的派生缓存。

**自定义视频布局：** 在中间相机栏先选主视角，再打开“导出视频”，主相机与模拟器BEV始终并列；可勾选其他相机、导航图、用户公开的模型预测以及控制数值，点击“按所选布局生成MP4”后下载。其他相机只来自本任务实际记录，缺失BEV如实提示，不生成替代观测。

视频标题同时显示实际方向、原始sensor ID和源帧号，例如`FRONT / rgb_0 | sensor 246`；方向使用与页面相同的相机元数据，不靠ID猜测。缺少方向时标注`DIRECTION UNKNOWN`，未采集图像时显示缺失状态。

多视图标题按面板宽度使用14–17像素字号；极长ID用省略号显示，完整ID仍在记录中，源帧号保持可见。

离线ZIP会附带打包时已就绪的MP4；重新导出视频或调整布局后，旧ZIP会标记为需要更新，再次“保存离线包”即可纳入当前视频。缓存检查读取视频状态、文件大小与修改时间，不将完整MP4读进内存。

配置默认值由 `video.main_sensor/bev_sensor`及`include_other_cameras/include_world_map/include_model_prediction/include_controls`提供。sensor字段填写实际ID，include字段必须为JSON布尔值，未知字段拒绝。布局只控制展示，不修改模型或测评；当前画面1280×720、10 fps，按记录的仿真时间保留完整路线。需要附加视图时会自动并列排版。ZIP包含所有已记录动作，按块延迟加载；原始资源采样也随包保存。

### 3.4 Benchmark接入

- `integration: "leaderboard_b2d"`：核对该checkout的生命周期入口，使用B2D观测接入。
- `integration: "sdk"`：用户代码主动发布路线、帧、图像和该benchmark真实结果。
- Bench2Drive-VL需要核对实际生命周期与可选VL hook，不能只改显示名称。
- CARLA客户端、Agent与benchmark必须兼容。CARLA 1.0与0.9.15环境分开；修改版本字符串不会使B2D自动兼容。

## 4. 多GPU任务与使用规则

先创建一个任务ID，再由各worker共用：

```bash
TASK_ID=$(bash "$SHOW/b2d-show.sh" --config "$CFG" new-task \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 10 --kind evaluation)
```

在各自已经启用模型环境的终端/调度器中，用相同ID、不同worker执行。下面展示一个worker：

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" run \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 10 --kind evaluation \
  --task-id "$TASK_ID" --worker-id part0_gpu0 -- \
  bash /work/my-evaluation/worker0.sh
```

另一个worker换成`part1_gpu3`与自己的官方命令；新终端需设置相同的`SHOW/CFG/TASK_ID`。路线分片、GPU与模拟器端口由用户原脚本决定。`--count`始终是整次任务总数。

任务按SGT时间、模型标签、数据名称、计划数量命名。同一任务不得混入不同模型/数据/profile。重复路线按逻辑ID与repetition去重，中断与作废尝试保留来源，不替代计划路线。

## 5. 数据存储与排错

```text
runs/<task-id>/
├── run.json / resolved_config.json    # 身份与配置快照
├── workers/<worker-id>/               # 原命令、日志、进程状态和资源历史
├── routes/<route-id>/
│   ├── route.json / map.json / result.json
│   ├── frames.sqlite3 / telemetry.jsonl
│   ├── images/                       # 真实RGB观测
│   └── video/replay.mp4 / export.json
└── exports/task-replay.zip
```

动作、CARLA frame和sensor frame是不同编号；回放只使用该动作之前可用的图像。输入校验和快照在入队前完成，队列满会返回`False`并记drop；写入失败会明确暴露。

```bash
bash "$SHOW/b2d-show.sh" --config "$CFG" status
curl --noproxy '*' http://127.0.0.1:29530/api/health
tail -n 80 "$SHOW/state/server_29530.log"
bash "$SHOW/b2d-show.sh" --config "$CFG" cleanup          # 预览当前策略
bash "$SHOW/b2d-show.sh" --config "$CFG" cleanup --apply  # 执行策略
bash "$SHOW/b2d-show.sh" --config "$CFG" stop             # 仅停止网页
```

网页服务会周期性执行保留策略；长期保存应固定任务或调整策略。视频要等当前路线结束，ZIP要等整次任务结束；生成后仍需从浏览器下载到本机。

## 6. 开发与验证

```bash
cd "$SHOW"
"$E2E_SHOW_PYTHON" -m pip install -r requirements-dev.txt
"$E2E_SHOW_PYTHON" -m pytest tests -q
node tests/test_web_logic.js
```

协议fixture、保存数据重放、真实模拟器运行和正式模型测评分别标明范围。正式分数来自官方结果；路线执行结束、到达终点和无违规分别展示。资源指标的含义与独立用法见[资源模块](GPU-CPU-usage-record/README.md)。

### 6.1 通信接口与加载

页面通过同源HTTP读取数据，不需要额外WebSocket端口；SSH只转发 `service.port`。JSON大于4 KiB时，支持gzip的客户端会收到压缩响应。动作摘要在SQLite层提取，完整动作按需读取；主画面先加载，资源/VL辅助信息后台刷新。重复GET合并，快速拖动只处理最新目标，不排队执行每个鼠标位置。

任务目录先按身份筛选，再读取命中任务的路线摘要，不扫描全部历史RGB或原生媒体目录。所选任务的容量在后台统计，每个服务最多一个扫描线程，不累积扫描队列；15秒后允许刷新，期间继续显示上次统计值。首次`storage_bytes: null`时显示“统计中”，不能按0字节解释。容量扫描不阻塞路线切换与动作刷新；清理仍按原有同步容量检查执行。

| 接口 | 输入 | 返回与边界 |
|---|---|---|
| `GET /api/health` | 无 | 服务身份、轮询间隔和存储根 |
| `GET /api/runs` | 可选`q`、`kind=test/evaluation` | 整次任务目录，任务身份不按GPU拆分 |
| `GET /api/runs/<task>/routes` | task ID | 任务状态、路线与官方结果摘要 |
| `GET …/routes/<route>/frames` | `after=-1&limit=2000&summary=1` | `{frames,next}`；seq从0开始，action_index从1开始；摘要只含定位/时间/位姿/控制。每次最多2,000条、约4 MiB原始JSON |
| `GET …/routes/<route>/frame` | `seq=数字`或`seq=latest` | `{frame}`；读取不晚于目标seq的最近已记录动作，`display_images`各自携带源sensor frame及角色 |
| `GET …/routes/<route>/map` | 无 | 已记录的道路、参考路线；未生成时`missing`为true，页面自动补载 |
| `GET …/routes/<route>/trajectory` | 无 | 最多5,001个真实采样位姿，用于全路线导航；不替代逐动作原始记录 |
| `GET …/resources` | `worker`、`limit=1..180`、可选UTC ISO时间`at` | 所选worker的有界历史，其他worker最近1个；按动作时刻匹配 |
| `POST /api/policy` | 完整retention JSON对象 | 校验并保存当前缓存策略，返回规范化值 |
| `POST …/routes/<route>/export` | `{"layout":{…}}` | 路线结束后排队；GET同地址查状态，`…/video`流式读取MP4 |
| `POST /api/runs/<task>/archive` | `{}` | 整次任务结束且计划路线齐备后封存；GET同地址查状态，`…/archive/download`下载ZIP |

只允许loopback Host；POST要求同源与`application/json`。非法结构返回明确错误；队列满返回429、连接满返回503。单请求15秒超时，在线轮询继续重试；同一时刻不重叠执行轮询，旧任务/路线响应不得覆盖新选择。静态文件及图像不强制长期本机HTTP缓存，视频/ZIP走分块传输，关闭视频弹窗会卸载视频源。

若使用全局代理，确保 `127.0.0.1/localhost`直连。诊断建议：

```bash
curl --noproxy '*' http://127.0.0.1:29530/api/health
```

连接恢复依赖本机SSH转发仍在运行；脚本最多连续重试3次短失败，关闭窗口后需重新运行本机脚本。查看器不会擅自关闭VPN、代理或未知端口进程。
