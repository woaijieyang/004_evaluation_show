# E2E-AD-show

面向端到端自动驾驶研究的通用测评可视化工具。将**任务进度、官方 benchmark 指标、相机与 BEV、车辆动作、导航、模型公开输出、资源占用**放在同一个界面，支持实时查看、按动作回放、离线包和 MP4 导出。

**工具不实例化模型、不加载权重、不提供训练或推理替代入口。** 使用者保留自己的官方测评命令；预测结果通过 SDK 或显式传入的 adapter 发布。TCP、VAD 等名称只作为使用者登记的任务元数据，本项目没有模型依赖。

## 1. 项目架构

```text
E2E-AD-show/
├── README.md                         # 从这里了解架构、使用边界和快速启动
├── .gitignore                        # 排除环境、权重、逐帧缓存和本机配置
└── 001-bench2drive/                   # 当前实现：CARLA / Bench2Drive 与通用 SDK
    ├── README.md                     # 完整接入、配置、排错与数据协议
    ├── b2d-show.sh                    # 统一入口：run/start/stop/doctor/export/new-task
    ├── requirements.txt              # 查看器依赖；不安装任何模型框架
    ├── config/
    │   └── example.json              # 可复制的通用配置；环境路径由使用者设置
    ├── bootstrap/sitecustomize.py     # 仅当前测评子进程启用的观测入口
    ├── b2d_show/
    │   ├── cli.py                    # 保留原命令，登记 task/worker、启动记录与监控
    │   ├── integration.py            # Bench2Drive 生命周期、传感器、控制与官方结果观测
    │   ├── sdk.py                    # 其他 benchmark / 用户模型的结构化发布接口
    │   ├── storage.py                # 有界异步队列，SQLite / JPEG / JSONL 持久化
    │   ├── presentation.py           # BEV GT 本车投影、红框、展示增强与有界缓存
    │   ├── server.py                 # 按任务/路线访问的 HTTP API、搜索与资源读取
    │   ├── video.py                  # 主图＋BEV并列视频、整任务离线回放包
    │   └── common.py                 # 配置、目录边界、任务命名、原子元数据写入
    ├── web/                          # 实时/回放界面，原生 HTML / CSS / JavaScript
    │   ├── index.html                # 指标、画面、动作、回放、资源板块
    │   ├── app.js                    # 任务/协议、播放时钟、交互与离线加载
    │   ├── scene.js                  # 统一相机滑条、既有BEV、导航与图表渲染
    │   └── style.css                 # 白底布局、字体层级与响应式排版
    ├── GPU-CPU-usage-record/          # 独立资源监控模块，不依赖任何模型
    │   ├── README.md                 # 指标含义、单独使用方法
    │   ├── monitor.py                # /proc与GPU采样、任务进程树、资源历史
    │   ├── panel.js                  # worker/GPU切换、历史曲线和进程表
    │   └── panel.css                 # 资源小板块样式
    ├── examples/user_adapter.py      # 用户公开输出转换接口示例，不加载模型
    ├── tests/                        # 隔离协议回归；不等同于真实模型测评
    └── docs/                         # 详细接口、设计说明、实测证据及限制
```

当前所有共用能力集中在 `001-bench2drive`，按功能模块组织；接入其他模型无需复制项目。其他 benchmark 优先使用 SDK 或新增 benchmark adapter，而不是给每个模型写一套查看器。

## 2. 数据如何流动

```mermaid
%%{init: {'theme':'base','themeVariables':{'fontSize':'15px','primaryColor':'#16495b','primaryTextColor':'#ffffff','primaryBorderColor':'#3f7b8a','lineColor':'#718e9d'}}}%%
flowchart TB
    subgraph R1["官方执行与观测"]
        direction LR
        A[用户原有官方命令] --> B[原模型 / Agent / Simulator] --> C[Benchmark 接口 或 SDK]
    end
    C --> D
    subgraph R2["同一 task 内的模块"]
        direction RL
        D[多 GPU worker] --> E[路线 / 动作 / 观测 / 官方结果] --> F[实时与历史界面]
    end
    U[用户可选 adapter] --> C
    D --> R[GPU-CPU-usage-record]
    R --> F
    F --> G[离线 ZIP / 主图＋BEV MP4]
    click C "001-bench2drive/b2d_show/sdk.py" "查看数据发布接口"
    click D "001-bench2drive/b2d_show/cli.py" "查看任务与worker组织"
    click E "001-bench2drive/b2d_show/storage.py" "查看存储"
    click R "001-bench2drive/GPU-CPU-usage-record/README.md" "查看资源模块"
    click G "001-bench2drive/b2d_show/video.py" "查看导出"
```

- **模型与环境由用户加载。** 包装器只执行 `--` 后面的命令；它不替换官方 evaluator、不计算新的控制动作、不接管仿真 tick。
- **任务身份由 task-id 确定。** 同一任务的所有 GPU worker 使用同一个 ID，各自保存日志；任务搜索和加载按完整任务进行。
- **GT 与预测分开。** 俯视 RGB 来自相机，本车红框/周车/信号灯来自 CARLA GT；模型轨迹、检测等必须由用户发布，缺失就明确显示缺失。
- **分数以官方结果为准。** 实时 criterion 完成度只表示当前进度，DS/RC/IS 来自官方统计；显示已有多少条评分，不将子集均值冒充完整 benchmark 成绩。

## 3. 快速开始

服务器侧需要 Linux、Python 3.8+、`ffmpeg`；资源 GPU 查询使用现有 `nvidia-smi`。浏览器客户端无需 CARLA、GPU 或模型权重。

```bash
cd 001-bench2drive
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp config/example.json config/default.json

# 修改为自己的安装路径；工具不下载或安装 CARLA / benchmark / 模型。
export CARLA_ROOT=/your/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/your/path/to/Bench2Drive
export E2E_SHOW_PYTHON="$PWD/.venv/bin/python"
bash b2d-show.sh doctor --profile bench2drive_0915
bash b2d-show.sh start
```

测评仍使用模型原环境。在实际 worker 的启动命令前包装：

```bash
SHOW=/your/path/to/E2E-AD-show/001-bench2drive
bash "$SHOW/b2d-show.sh" run \
  --profile bench2drive_0915 \
  --model MyModel --dataset Bench2Drive_val --count 10 --kind evaluation \
  --label '10类场景测评' -- \
  bash /your/path/to/official_evaluation.sh <原脚本的实际参数>
```

这里 `<原脚本的实际参数>` 是用户自己的参数，不能按字面直接运行；模型加载入口始终是官方脚本。可视化 Python 与模型 Python 可以不同，通过 `E2E_SHOW_PYTHON` 明确选择。

默认地址为 `http://127.0.0.1:29530`。远端使用 SSH 转发后，在本机浏览器打开该地址：

```bash
ssh -N -L 127.0.0.1:29530:127.0.0.1:29530 <你的服务器别名>
```

完整字段和接入例子见 [001-bench2drive/README.md](001-bench2drive/README.md)。

## 4. 命名、分类和多 GPU

```text
20261130_210733-MyModel-Bench2Drive_val-10
└── workers/
    ├── part0_gpu0/                   # 仅是worker来源，不另建完整任务
    └── part1_gpu3/
```

目录名按 **SGT 时间－模型－数据名称－计划路线数量** 生成；同秒重名时才加短随机后缀。`--kind test` 表示调试测试，`--kind evaluation` 表示正式测评；旧记录没有分类信息时显示为历史，不能猜成正式结果。

多 GPU 先调用 `new-task` 获得 ID，再给每个 worker 传相同 `--task-id`、不同 `--worker-id`。同一 ID 不允许混入不同模型、数据集、数量或版本配置。页面可组合搜索时间、模型、数据名、数量，并按测试/测评分类筛选。

## 5. 保存、回放和资源

- 相机与 BEV 固定并列；动作条按已记录动作数量组织，运行中也可拖回历史。
- BEV 红框由相机内外参与本车 GT box 投影得到；旧记录缺尺寸时使用明确标注的本车定位框。
- MP4 默认主相机＋BEV，可选其他相机、地图、轨迹和控制并列。
- 整任务 ZIP 包含全部路线、图片、遥测与资源历史。完整解压后打开 `index.html`；不要用浏览器 Ctrl+S 代替导出。
- CPU/RAM 记录当前 worker 的进程树；GPU 同时展示整卡负载和本 worker 显存。整机/整卡数据包含其他用户，不能当作单模型独占用量。
- 缓存配置按完整任务计算，默认最近 10 次、其余 12 小时后可清理；运行中、导出中和手动保留的任务受保护。遥测、官方结果和资源记录保留。

## 6. 验证与发布边界

单元/协议测试、可视化接入诊断、完整路线终态和驾驶成功是不同层次。真实路线被堵住或违规时，应保留官方失败信息；不能为了让查看器验收通过而修改模型输出或评分规则。

本仓库发布工具源码、配置模板、文档和经核验的验收报告；不上传模型权重、数据集、虚拟环境、逐帧缓存、服务器私有路径配置或正在运行的状态文件。实际模型命令和完整日志保留在使用者自己的任务目录。

当前验收状态见 [验收状态](001-bench2drive/docs/验收状态.md)。只有完成声明中的实际检查后才会更新为通过；发布前会再次核对真实路线数量和产物。


## 7. 检查工具本身

```bash
cd 001-bench2drive
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
```

协议回归使用隔离fixture，不需要加载任何模型，不计入真实路线数量。需要真实CARLA/模型的完整验收，必须另外运行用户的官方测评命令。配置模板副本也会独立验证，避免只能在原部署者的私有配置中工作。

端口隔离覆盖当前CARLA0.9.15的RPC、stream、secondary与TM端口。中断或作废的尝试保留供排查，但不计入完整任务；同一路线的重试按逻辑ID去重。

## 8. 界面与接口

顶部为导航、统一相机主画面和保留的BEV。相机视角滑条选择sensor，动作时间轴选择时刻；8档倍速为0.5、0.75、1、1.25、1.5、2、2.5、5。资源、模型输出、事件、原始帧与语言数据使用可折叠检查器。

模块职责与数据shape见 [界面与通用接口](001-bench2drive/docs/界面与通用接口.md)。模型专属加载和Tensor转换留在用户工程；工具只接收统一数据，模型名称仅为任务标签。
