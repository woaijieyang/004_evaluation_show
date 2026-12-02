# E2E-AD Show

面向 E2E 自动驾驶测评的观察与回放工具：在同一页面查看**路线、Agent 相机、模拟器 BEV、车辆控制和官方指标**，支持实时观看、历史回放与视频导出。

[快速使用](#1-用户使用手册) · [一键脚本](launchers/template/README.md) · [测评接入契约](001-bench2drive/docs/接入契约.md) · [模块与配置](001-bench2drive/README.md)

| 模块 | 用途 | 独立入口与页面 |
|---|---|---|
| [001-bench2drive](001-bench2drive/README.md) | B2D / 自定义 CARLA 测评、通用记录与导出核心 | b2d-show.sh，29530 |
| [002-bench2drive-VL](002-bench2drive-VL/README.md) | B2D-VL 官方问答链、公开语言与 gate 观察；复用公共核心 | b2dvl-show.sh，29540 |

克隆整个仓库后使用，各模块的配置、任务存储和网页服务独立；不包含模型权重或加载器。

## 1. 用户使用手册

### 1.1 5880：直接启动

脚本统一在 **[launchers/template](launchers/template/README.md)**。服务端文件是5880的真实入口；本机文件是已填好5880参数的模板。

**① 5880远程终端，运行一次：**

```bash
bash /shareNFS_40/24_ZhangXin/E2E-AD-show/launchers/template/start_server_5880.sh
```

**② 本机运行对应文件，自动转发并打开浏览器：**

| 本机系统 | 文件 | 怎么运行 |
|---|---|---|
| Windows | [open_show_windows.cmd](launchers/template/open_show_windows.cmd) | 双击；或PowerShell输入 `& ` 后拖入文件、回车 |
| macOS | [open_show_macos.sh](launchers/template/open_show_macos.sh) | Terminal输入 `bash ` 后拖入文件、回车 |

若从GitHub下载，使用文件页的 **Download raw file** 保存原文件；这两个本机脚本可以单独使用，无需下载模型或环境。

**③ 完成SSH认证，保持转发窗口打开。** 默认打开 **http://127.0.0.1:29530/**。Windows沿用本机已有的5880别名；Mac使用已填写的用户/IP，需要这台Mac已有有效的SSH认证方式。脚本不包含密钥或密码。

服务器负责模拟器、模型和网页服务；Windows/Mac只负责转发及浏览器显示。结束本机转发不会停止测评，但在线页面会断开。窗口运行期间脚本会尝试恢复异常退出的SSH连接；连续失败会留下错误提示。

**查看 Bench2Drive-VL：三种脚本末尾均加 `vl`，自动切换到 29540。**

```bash
# 5880 服务器
bash /shareNFS_40/24_ZhangXin/E2E-AD-show/launchers/template/start_server_5880.sh vl
# macOS 本机
bash ./open_show_macos.sh vl
```

```powershell
# Windows 本机 PowerShell
& .\open_show_windows.cmd vl
```

官方模型服务、原测评参数、问答来源和独立配置详见[VL 模块使用手册](002-bench2drive-VL/README.md#2-在官方测评外加一层包装)。直接双击 Windows 脚本仍默认打开 B2D 页面。

### 1.2 页面怎么看

| 区域 | 数据来源 | 操作 |
|---|---|---|
| 左侧导航 | 模拟器道路、参考路线、实际行驶与GT actor | 跟随本车、缩放、查看全路线 |
| 中间相机 | 本次Agent实际配置并采集的RGB相机 | 下拉框或滑条选视角；名称来自配置的ID与朝向 |
| 右侧BEV | 模拟器俯视RGB＋本车GT框 | 独立于模型输入；不是模型生成的BEV |
| 下方动作与评分 | Agent实际控制、官方benchmark结果 | 按动作定位，查看油门／刹车／转向与DS/RC/IS |
| 折叠检查器 | 资源、公开预测、事件和帧来源 | 按需展开；预测只有用户发布后才显示 |

视角来自本次Agent配置，列表开放已有实际图像的相机，不预设固定视角数量。没有方向信息的ID会明确标注；独立模拟器BEV不混入中间的Agent相机列表。

模拟器俯视RGB在测评执行时独立采集；未采集的画面无法回放。BEV保持真实RGB来源，GT红框是展示标注。

### 1.3 回放与保存

1. 左侧选择任务和路线。运行中点**“跟随实时”**；拖动**动作时间轴**回看已经记录的动作。
2. 用播放、逐步按钮和 **0.5 / 0.75 / 1 / 1.25 / 1.5 / 2 / 2.5 / 5 倍速**查看历史；相机切换不改变动作时刻。
3. 保存视频：路线结束后点**“导出视频”** → 选布局 → 生成MP4 → **“下载到本机”**。
4. 保存交互回放：整次任务结束后点**“保存离线包”** → 等待生成 → 下载ZIP → **完整解压后打开 `index.html`**。

MP4默认主相机＋BEV并列；其他相机、导航与动作可选。ZIP提供路线选择和动作滑条。不要用浏览器 `Ctrl+S` 代替导出，也不要只复制ZIP中的一个HTML文件。

**缓存和内存怎么控制：** 左侧“存储与保留 → 缓存设置”可直接修改最近保留任务数、到期小时、容量阈值，以及允许自动删除的图像／MP4／ZIP。默认保留最近10次，其余结束12小时后清理；派生缓存超过50 GiB时，会提前清理未受保护的旧任务，目标回落至40 GiB。运行中、导出中和手动保留任务不删；评分、控制遥测与资源原始记录保留。取消全部数据类型即可关闭自动清理。

例如：保留最近20次、其余48小时、只清MP4和ZIP，就填 `20 / 48`，只勾选“MP4视频”和“离线ZIP包”。容量规则独立于时间规则；若也不希望提前清理，勾选“不按容量清理”。每60秒检查一次，受保护的数据过多时会报告仍超额，不会强删。

在线查看不把整次任务下载到本机：页面最多保留2,000条轻量动作摘要和当前完整动作，拖动到其他区间再读取；离线回放最多缓存两个数据块。视频与ZIP在服务器生成，只有点击下载才保存到本机。采集队列默认128 MiB、单帧64 MiB，配置与其他边界见[内存与缓存限制](001-bench2drive/README.md#33-缓存内存和视频导出)。这些是工具的数据缓冲限制，不代表整个浏览器、CARLA或模型的总内存上限。

### 1.4 换服务器：只改模板开头

| 参数 | 5880示例 | 改成什么 |
|---|---|---|
| `SSH_TARGET` | Windows为已有SSH别名；Mac为用户/IP | 新服务器的 `用户@IP` 或本机别名 |
| `SSH_PORT` | `22` | SSH端口；5880是机器名称 |
| `LOCAL_PORT` | `29530` | 本机空闲端口，例如 `29531` |
| `REMOTE_PORT` | `29530` | 服务器网页配置的 `service.port` |

例如新服务器是 `alice@10.0.0.8`、网页端口 `29630`：将四项改为 `alice@10.0.0.8 / 22 / 29531 / 29630`，脚本自动打开本机 `http://127.0.0.1:29531/`。可选私钥路径、服务器路径适配见[模板短说明](launchers/template/README.md#2-换服务器时只改文件开头)。

首次部署新服务器、手动SSH转发或VS Code方式见[手动安装与访问](docs/manual-access.md)。本机已经能普通SSH登录服务器，是模板能连接的前提。

### 1.5 遇到问题

| 现象 | 处理 |
|---|---|
| `Failed to fetch`、画面不更新 | 确认本机转发窗口仍运行；重新运行本机脚本。页面会重试，恢复后保留任务选择 |
| SSH 正常，但访问返回 `502` | 按[本机代理与直连检查](launchers/template/README.md#4-本机代理与直连检查)区分代理错误与转发故障；一键脚本的健康检查已经绕过代理 |
| 本机端口占用 | 改模板 `LOCAL_PORT=29531`，不要结束未知进程 |
| 右侧BEV为空 | 先区分网络未连通与记录没有俯视RGB；没有采集的图像无法恢复 |
| 中间相机只有一路 | 核对该次Agent实际配置与记录，不代表工具固定只支持一路 |
| 画面加载慢 | 资源历史按展开状态加载；检查相机尺寸、采样频率和网络带宽 |
| 想长期保留 | 左侧“存储与保留”中固定任务，或调整默认最近10次／其余12小时策略 |

## 2. 接入自己的测评

在模型原环境中保留完整官方命令，只加一层包装。下面路径是需要替换的例子：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
export E2E_SHOW_PYTHON=/absolute/path/to/viewer-env/bin/python

bash "$SHOW/b2d-show.sh" --config "$SHOW/config/default.json" run \
  --profile bench2drive_0915 --model MyPlanner \
  --dataset Bench2Drive_val --count 5 --kind evaluation -- \
  bash /work/my-evaluation/official_worker.sh
```

工具不加载模型、权重或控制器。`--`后必须保留你原来能运行的命令及全部参数；模型预测由可选的用户adapter发布。必填参数、配置分组、多GPU和SDK边界统一见[接入契约](001-bench2drive/docs/接入契约.md)。

## 3. 项目结构

```text
E2E-AD-show/
├── README.md                 # 通用用户手册：从启动到观看、回放与保存
├── launchers/template/       # 5880实际服务器入口、两种本机模板与短说明
├── docs/manual-access.md     # 首次安装与手动访问，日常使用不必阅读
├── 001-bench2drive/           # 公共记录与 B2D 接入；002 直接复用此核心
│   ├── README.md             # B2D专属用法、配置示例、模块职责与排错
│   ├── b2d-show.sh           # 公开命令入口
│   ├── b2d_show/             # 接入、独立模拟器观测、记录、服务和导出
│   ├── web/                 # 三栏画面、动作时间轴与检查器
│   ├── GPU-CPU-usage-record/ # 独立资源采样模块
│   ├── config/example.json  # 服务端配置模板
│   └── docs/                 # 接入契约、架构数据流及归档证据
└── 002-bench2drive-VL/        # B2D-VL 生命周期与问答展示，独立端口和任务目录
    ├── README.md             # VL 使用手册、官方命令、公开输出与配置责任
    ├── b2dvl-show.sh          # VL 公开命令入口；复用 001 的 CLI / SDK
    ├── b2dvl_adapter.py       # 观察官方问答链、参考节点和真实回答
    ├── config/example.json   # VL 框架 profile 与服务、采集、保留策略
    └── web/                  # VL 页面与问答组件；复用公共回放、图像和导出
```

[模块职责与配置](001-bench2drive/README.md) · [显示协议](001-bench2drive/docs/架构与数据流.md) · [数据流与验证](001-bench2drive/docs/架构与数据流.md#5-验证入口)

脚本与协议测试、真实模拟器诊断、完整官方路线和驾驶成功分别记录。具体模型与权重留在用户工程；仓库不上传逐帧缓存、数据集、环境、密钥或私有配置。
