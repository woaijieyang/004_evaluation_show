# CARLA / Bench2Drive 可视化接口

实时看测评，结束后按任务、路线和动作回放。整体架构见 [根目录 README](../README.md)。

**本工具不加载模型。** 使用者保留官方测评命令、模型环境和权重；通过 Bench2Drive 观测接口或通用 SDK 发布真实数据。可选 adapter 只转换公开输出。

## 1. 启动与环境

需要 Python 3.8+、[requirements.txt](requirements.txt) 中的查看器依赖，以及系统 ffmpeg。模型继续使用自己的环境。

```bash
cd /your/path/to/E2E-AD-show/001-bench2drive
cp config/example.json config/default.json
export CARLA_ROOT=/your/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/your/path/to/Bench2Drive
export E2E_SHOW_PYTHON=/your/viewer/environment/bin/python
bash b2d-show.sh doctor --profile bench2drive_0915
bash b2d-show.sh start
```

在实际运行 evaluator 的 worker 中包装原命令：

```bash
SHOW=/your/path/to/E2E-AD-show/001-bench2drive
bash "$SHOW/b2d-show.sh" run \
  --profile bench2drive_0915 \
  --model MyModel --dataset Bench2Drive_val --count 10 --kind evaluation \
  --label '10类交互场景' -- \
  bash /your/path/to/official_evaluation.sh <原来的真实参数>
```

尖括号内容由用户替换，不能按字面运行。工具不激活模型环境，不改变控制模式或评分。若使用 SLURM、容器或 nohup，应包装真正执行模型的 worker，而不是立即返回的提交命令。

浏览器地址默认为 http://127.0.0.1:29530；远程使用 SSH 或 VS Code 转发。本机浏览器不加载模型和 CARLA。配置按 --config、config/default.json、config/example.json 的顺序选择。workspace_root 限制写入边界，storage_root 相对工具目录解析。

## 2. 命名、分类、多 GPU 与搜索

| 参数 | 用途 |
|---|---|
| --model | 用户登记的模型名称，不据此导入网络 |
| --dataset | 数据名称，例如 Bench2Drive_val |
| --count | 完整任务计划路线数，不是单个 GPU 的数量 |
| --kind test | 调试、接入和功能测试 |
| --kind evaluation | 正式测评 |
| --task-id | 完整任务身份；所有 GPU worker 共用 |
| --worker-id | 任务内唯一的派发来源 |
| --adapter | 用户输出转换文件；可选，不负责模型加载 |

目录按 **SGT时间-模型-数据名称-计划数量** 命名，例如 20261130_210733-MyModel-Bench2Drive_val-10。只有同秒重名时加短后缀。旧记录没有分类信息时显示历史，不擅自判为正式测评。

```bash
TASK_ID=$(bash "$SHOW/b2d-show.sh" new-task \
  --model MyModel --dataset Bench2Drive_val --count 10 --kind evaluation)

# 下列两条分别交给现有调度器，路线划分和 GPU 由原脚本决定。
bash "$SHOW/b2d-show.sh" run --model MyModel \
  --task-id "$TASK_ID" --worker-id part0_gpu0 -- bash /path/worker0.sh
bash "$SHOW/b2d-show.sh" run --model MyModel \
  --task-id "$TASK_ID" --worker-id part1_gpu3 -- bash /path/worker1.sh
```

页面可组合搜索时间、模型、数据名称和数量，并按测试/测评筛选。API 同样支持 GET /api/runs?q=MyModel%20Bench2Drive_val%2010&kind=evaluation。GPU 不充当任务身份。

## 3. 官方 benchmark 观测链

```text
官方 evaluator
├── _setup_simulation              # 核对CARLA服务端版本，限定本次拥有引擎的清理
├── _load_and_run_scenario         # 每条路线建立独立记录
├── ScenarioManager.load_scenario # 获取真实地图、参考路线、ego和相机规格
├── AutonomousAgent.__call__       # 原样执行agent，记录返回控制与耗时
│   ├── SensorInterface.get_data   # 记录实际观测和sensor frame
│   └── 用户公开输出接口           # 可选，不修改模型决策
└── _register_statistics           # 保存官方评分与违规结果
```

顶部 benchmark 板块显示官方终态/计划数量、当前路线完成度、DS/RC/IS、驾驶完成与失败情况。DS、RC、IS 分别来自官方 score_composed、score_route、score_penalty；均值写明已包含多少条评分，不冒充完整 benchmark 成绩。

实时完成度来自 RouteCompletionTest.actual_value。进程退出、路线执行结束、车辆完成路线、违规与否是不同信息。blocked、碰撞、红灯等官方结果原样保留。

地图上的周车、行人和信号灯来自 CARLA GT，不是模型识别结果。模型轨迹、检测或 anchor 必须由用户显式发布并标明坐标系。

## 4. 用户模型输出接口

在自己实际推理返回后发布，不另建模型或重复推理：

```python
from b2d_show.sdk import publish_prediction

publish_prediction({
    'source': 'MyPlanner',
    'coordinates': 'vehicle_local_x_forward_y_right',
    'world_transform_verified': False,
    'paths': [{'name': 'selected',
               'points': waypoints.detach().cpu().tolist()}],
})
```

points 是 (T,2) 或 (T,3) 的列表，T 是轨迹点数量；网络若输出(B,T,2)，先选择当前batch样本，B是batch size。轴方向、原点与单位由发布者保证。未验证 world 转换时只在模型局部坐标板块显示，不与世界路线混画。

接口创建独立 JSON 快照，拒绝 NaN 与超过 2 MiB 的单步结果；不要发布整张计算图或全量 feature。可以添加 detections、anchors 等 JSON 字段保存到记录；**当前界面尚未为所有自定义检测字段提供通用绘制器**，不能把已记录误称为已展示。

若不改模型文件，参考 [examples/user_adapter.py](examples/user_adapter.py)。用户填写 HOOKS 中真实的 module、class、method、extract(module, output)，启动时添加 --adapter /path/to/my_adapter.py。默认 HOOKS 为空，不自动拦截任何模型。kind=navigation 时提取结果进入 frame.navigation，其余默认作为 prediction。

## 5. 其他 benchmark：通用 SDK

```python
from b2d_show.sdk import EvaluationRecorder

recorder = EvaluationRecorder()
recorder.start_route({'route_index': episode_id,
                      'route_name': episode_name}, map_data)
recorder.record({
    'carla_frame': simulator_frame,
    'sim_time': simulation_seconds,
    'pose': {'xyz': [x, y, z], 'yaw': yaw_degrees},
    'control': {'throttle': throttle, 'brake': brake, 'steer': steer},
    'prediction': public_prediction,
}, images={'CAM_FRONT': (sensor_frame, rgb_array)})
recorder.end_route({'official_result': official_result})
```

rgb_array 为 numpy.ndarray，dtype=uint8，shape=(H,W,3)，RGB 通道顺序。pose.xyz 是米，CARLA世界坐标x/y水平、z向上；yaw 为度。控制保留原 agent 输出；carla_frame 和 sim_time 使用真实帧号与仿真秒数，无对应数据不要伪造。

使用 integration=sdk 的 profile。切换 Bench2Drive-VL 等 benchmark 不仅是改名称，需要验证其生命周期或用 SDK 对接。

## 6. BEV 本车红框与清晰度

中间是**CARLA俯视RGB**，不是网络 BEV feature。

- 新记录保存本车 GT box 的局部顶点，按相机内外参投影为红色轮廓，标为 EGO GT。
- 旧记录没有本车尺寸时，仅投影ego原点，显示 EGO GT / POSITION 定位框，不猜测车型长宽。
- 复用旧图时读取该图采集时刻的数据，不使用当前动作的位姿代替。
- 原始 JPEG 不覆盖；网页为独立 PNG 展示副本，离线 ZIP 和 MP4 共用同一投影逻辑。

[presentation.py](b2d_show/presentation.py) 中相机坐标 q=Rᵀ(p−t)，深度为 q_x，f=W/[2tan(FOV/2)]，u=f·q_y/q_x+W/2，v=−f·q_z/q_x+H/2。相机后方的点不投影。

| 配置项 | 作用 |
|---|---|
| capture.bev_max_width | BEV缓存宽度上限，默认1024 |
| capture.bev_jpeg_quality | 默认95，BEV使用4:4:4色度采样 |
| capture.bev_camera.enabled | 调整指定可视化相机，模板默认关闭 |
| capture.bev_camera.sensor_id | 用户指定的可视化相机ID |
| capture.bev_camera.width / height | 推荐1024×1024的原始渲染分辨率 |
| capture.bev_camera.disable_blur | 仅去除模糊并对焦本车；保留曝光和tone mapping |

只对专用于可视化的相机开启调整。若它参与模型输入，用户需先核验影响。工具不创建额外相机；提高原始分辨率会增加渲染负载。历史512图放大到1024不能恢复已丢失细节。

## 7. GPU-CPU-usage-record

实现和独立用法见 [资源监控说明](GPU-CPU-usage-record/README.md)。每个 worker 自动记录进程树，默认 CPU/RAM 每2秒采样；GPU查询后台执行，并独立标出实际采样时间。

CPU 单核满载为100%，多核可超过100%；RSS为进程树之和，共享页可能重复计数。整机CPU和整卡利用率包含其他用户；本worker显存按自身进程树PID统计。缺失或超时显示错误，不把未知数值冒充零。

动作回放通过记录墙钟时间关联资源历史；它与仿真时间不同。

## 8. 存储、回放与导出

```text
runs/<时间-模型-数据-数量>/
├── run.json / resolved_config.json        # 任务身份、配置快照
├── workers/<worker-id>/
│   ├── worker.json / evaluation.log       # 原命令、进程身份与退出状态
│   └── GPU-CPU-usage-record/
│       ├── samples.jsonl                 # 资源完整历史
│       └── latest.json
├── routes/<route-id>/
│   ├── route.json / map.json / result.json
│   ├── frames.sqlite3 / telemetry.jsonl   # 动作和观测帧关联
│   ├── images/                           # 真实RGB观测
│   └── video/replay.mp4 / export.json
└── exports/task-replay.zip                # 整任务离线回放包
```

动作序号为 seq+1。动作、CARLA frame、sensor frame 是不同编号；图像采样频率低时明确显示复用来源。运行中的任务也能向前拖动动作条；历史任务可从开头回放。

MP4 默认主相机＋BEV并列，其他相机、地图、模型轨迹、动作可选。ZIP 包含整任务所有路线和资源历史，完整解压后打开 index.html；不要在ZIP内预览，或用Ctrl+S保存页面代替导出。文件生成和保存到Windows是两个步骤。

## 9. 缓存与常用命令

默认按完整任务保留最近10次，其他任务12小时后可清理。用户可以修改数量、时长或禁用按时间过期。运行中、导出中和手动保留任务受保护。清理只影响图像/视频/离线包，遥测、官方结果和资源历史保留。

```bash
bash b2d-show.sh status
bash b2d-show.sh list
bash b2d-show.sh export <task-id> <route-id>
bash b2d-show.sh cleanup           # 只预览
bash b2d-show.sh cleanup --apply   # 执行当前策略
bash b2d-show.sh stop              # 只停页面，不停模型
```

## 10. 验证边界

当前状态见 [验收状态](docs/验收状态.md)。协议fixture、接入诊断、完整路线终态和驾驶成功分别报告。真实测评必须核对官方结果、真实动作帧、图像、资源记录与回放；不能通过修改模型控制或评分来“通过”查看器验收。


曝光设置的真实配对验证见[图像采集验证](docs/图像采集验证/README.md)。旧的disable_postprocess字段仅作兼容别名，当前只关闭模糊，始终保留曝光；早期已经采集的偏暗RGB保持原样并标注限制。

## 界面操作与接入边界

导航、相机、现有BEV置于顶部，信息数据在下方。相机主画面通过独立视角滑条统一选择全部已记录sensor；动作时间轴单独选择记录时刻。倍速支持0.5×、0.75×、1×、1.25×、1.5×、2×、2.5×、5×。

模型、权重、预处理和输出字段转换由用户工程提供；工具不按模型名加载或分派。标准字段、数据shape和各文件职责见 [界面与通用接口](docs/界面与通用接口.md)。
