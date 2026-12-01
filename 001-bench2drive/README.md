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

`capture.bev_camera`只用于明确专供可视化的已有相机，不应借此调整模型输入。没有采集的俯视RGB无法回放。

### 3.3 缓存和视频

```json
"retention": {"keep_latest_tasks": 20, "ttl_hours": 48}
```

以上表示保护最近20次任务，其余任务结束48小时后可清理图像/视频/离线包；模板默认10次/12小时。`ttl_hours: null`表示不按时间过期。运行中、导出中及手动保留的任务受保护；遥测、官方结果和资源记录保留。也可在网页“缓存设置”中调整。

MP4默认主相机＋BEV并列；`video.main_sensor/bev_sensor`填写实际ID，`include_other_cameras/include_world_map/include_model_prediction/include_controls`决定附加内容。网页导出弹窗可选择本次布局。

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
