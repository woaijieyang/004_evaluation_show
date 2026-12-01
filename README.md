# E2E-AD-show

通用 E2E 自动驾驶测评可视化工具：实时查看、按动作回放、官方 benchmark 指标、相机与 BEV、导航、车辆控制、模型公开输出、GPU/CPU 记录，以及完整回放包和 MP4 导出。

## 1. 用户使用手册

**Windows、macOS 都可以打开页面。** CARLA、模型和采集程序运行在 Linux 服务器；本机运行 SSH 客户端和浏览器。浏览器需要图片解码和显示所用的内存，不会在本机加载 CARLA、模型或权重。

| 你当前的情况 | 阅读位置 |
|---|---|
| 服务器已经部署好，只想打开页面 | [启动已有服务](#12-启动服务器上已有的服务) → [Windows](#13-windows打开页面)／[macOS](#14-macos打开页面) |
| 第一次部署 | [首次安装](#11-首次安装仅在服务器尚未部署时执行) |
| 已使用 VS Code Remote SSH | [通过 VS Code 打开](#15-通过-vs-code-remote-ssh-打开) |
| 要接入自己的正式测评 | [接入命令实例](#16-接入自己的测评命令) |
| 要回放或保存到本机 | [页面操作](#17-实时查看与历史回放) · [下载 ZIP／MP4](#18-保存到-windowsmacos) |
| 想改端口、缓存、画质或版本 | [调整实例](#19-按自己的需要调整) |
| 无法连接或记录为空 | [常见问题](#110-常见问题) |

下文标明每段命令的执行位置。**“服务器终端”是 SSH 登录后的 Linux shell；“本机终端”是 Windows PowerShell 或 macOS Terminal。**

当前以 `001-bench2drive` 作为接入示例；SSH、浏览器、实时／回放和下载步骤是整个工具的通用用法。该模块的专属配置和代码职责放在项目内 README。

首次操作先在 Windows PowerShell 或 macOS Terminal 登录服务器：

```bash
ssh your-user@your-server
```

把地址换成自己的 `用户名@服务器地址` 或已经配置的 SSH 别名。登录后，在这个终端执行下面标注“服务器端”的步骤；打开网页时，再另开本机终端建立转发。

### 1.1 首次安装：仅在服务器尚未部署时执行

**在服务器终端执行。** 服务器需要 Python 3.8+、可用的 `venv`、`git` 和 `ffmpeg`；GPU 查询使用已有的 `nvidia-smi`。本工具不负责安装 CARLA、benchmark 或模型。

```bash
cd /absolute/path/to/your/workspace
git clone --branch 002-E2E-AD-carLA --single-branch \
  https://github.com/woaijieyang/004_evaluation_show.git E2E-AD-show
cd E2E-AD-show/001-bench2drive
SHOW="$PWD"

python3 -m venv .venv
"$SHOW/.venv/bin/python" -m pip install -r requirements.txt
export E2E_SHOW_PYTHON="$SHOW/.venv/bin/python"

# 只在不存在时创建配置，不覆盖已有部署。
if [ ! -f config/default.json ]; then
  cp config/example.json config/default.json
fi

# 换成已安装的真实目录。
export CARLA_ROOT=/absolute/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/absolute/path/to/Bench2Drive

bash b2d-show.sh doctor --profile bench2drive_0915
bash b2d-show.sh start
bash b2d-show.sh status
```

`doctor` 返回 `"ready": true` 表示配置、依赖和所需代码入口检查通过，**不表示模型已实际推理成功**。`start` 成功后打印页面地址；`status` 正常时包含 `"service": "E2E-AD-show"`。

安装位置不是固定的。记下实际的 `SHOW` 和 `E2E_SHOW_PYTHON`；后续示例里的绝对路径都要换成自己的值。修改完整配置的方法见[项目配置说明](001-bench2drive/README.md#2-配置文件与调整实例)。

### 1.2 启动服务器上已有的服务

**在服务器终端执行。** 已有环境无需再次创建 `.venv` 或重装依赖：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
export E2E_SHOW_PYTHON=/absolute/path/to/viewer-env/bin/python

cd "$SHOW"
bash b2d-show.sh start
bash b2d-show.sh status
```

`E2E_SHOW_PYTHON` 指向安装了查看器依赖的 Python；若首次安装使用了项目内 `.venv`，该路径就是 `"$SHOW/.venv/bin/python"`。若服务同配置已运行，`start` 会复用它，不会启动第二个相同服务。

只看已有记录无需启动 CARLA 或模型。默认网页只监听**服务器自身的** `127.0.0.1:29530`，下一步需要转发到本机。

### 1.3 Windows：打开页面

**本机 PowerShell A：** 先检查能否找到 SSH：

```powershell
Get-Command ssh
```

若没有此命令，在 Windows“可选功能”中安装 **OpenSSH 客户端**。然后建立转发：

```powershell
# 示例：替换为真实的“用户@服务器地址”，或已有的 SSH 别名。
$ShowServer = "your-user@your-server"
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:29530:127.0.0.1:29530 $ShowServer
```

如果本机已经能用 `ssh research-server` 登录，直接把变量改成 `$ShowServer = "research-server"` 即可。SSH 不是 22 端口时，在命令中增加 `-p 实际SSH端口`。

完成 SSH 认证后，终端没有新输出通常是正常现象；**保持 PowerShell A 打开**。另开**本机 PowerShell B**：

```powershell
Start-Process "http://127.0.0.1:29530/"
```

也可以在 Edge／Chrome 地址栏手动输入 **http://127.0.0.1:29530/**。不要把上述 PowerShell 命令输入服务器 Linux 终端。

### 1.4 macOS：打开页面

**本机 Terminal A：**

```bash
# 替换为真实地址，或已在这台 Mac 配置的 SSH 别名。
SHOW_SERVER="your-user@your-server"
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -L 127.0.0.1:29530:127.0.0.1:29530 "$SHOW_SERVER"
```

保持 Terminal A 打开，另开**本机 Terminal B**：

```bash
open "http://127.0.0.1:29530/"
```

也可以在 Chrome／Safari 等浏览器中手动输入该地址。Windows 中已有的 SSH 别名不会自动出现在 Mac；没有配置别名时，使用实际 `用户名@服务器地址`，并使用这台 Mac 自己的 SSH 认证配置。

两种系统的转发含义相同：

```text
本机浏览器 127.0.0.1:29530
          │
          └── SSH 隧道 ──> Linux服务器 127.0.0.1:29530
                             └── 读取服务器上的测评记录
```

### 1.5 通过 VS Code Remote SSH 打开

已在 VS Code 连接服务器时，可以替代手动 `ssh -L`：

1. 确认服务器网页服务已经启动。
2. 打开底部 **“端口 / Ports”** 面板。
3. 点击 **“转发端口 / Forward a Port”**，输入服务器网页端口 `29530`。
4. 在对应行点击 **“在浏览器中打开”**，或复制“本地地址”到本机浏览器。

VS Code 可能自动选择其他本地端口，以端口面板实际显示的地址为准。同一个本地端口选择一种转发方式即可。

### 1.6 接入自己的测评命令

**在服务器的模型环境中执行。** 单独启动页面不会自动采集所有 CARLA 任务，必须包装真正执行 evaluator 的 worker。

以下是一个**路径需要替换的完整命令示例**。假设你已有能独立运行的 `/work/my-evaluation/worker0.sh`，其内部调用模型官方测评入口：

```bash
SHOW=/absolute/path/to/E2E-AD-show/001-bench2drive
export E2E_SHOW_PYTHON="$SHOW/.venv/bin/python"

# 此时模型所需的 conda/venv 环境应已由你启用。
# 使用模板中的环境变量路径时，也需在此终端重新设置它们。
export CARLA_ROOT=/absolute/path/to/CARLA_0.9.15
export BENCH2DRIVE_ROOT=/absolute/path/to/Bench2Drive

bash "$SHOW/b2d-show.sh" run \
  --profile bench2drive_0915 \
  --model MyPlanner --dataset Bench2Drive_val --count 5 \
  --kind evaluation --label '5类场景正式测评' -- \
  bash /work/my-evaluation/worker0.sh
```

将 `--` 后面的整段命令替换成你**原来已经能运行的官方命令及全部参数**；上面的 worker 文件不是本仓库附带的脚本。

| 示例参数 | 你可以怎样改 |
|---|---|
| `--model MyPlanner` | 改成自己的显示名称；工具不会据此加载模型 |
| `--dataset Bench2Drive_val` | 改成真实数据名称，用于任务命名和搜索 |
| `--count 5` | 改成整次任务的计划路线总数，不是某张 GPU 的数量 |
| `--kind evaluation` | 调试时改成 `test`，与正式测评分开 |
| `--profile bench2drive_0915` | 必须对应配置中已存在、核验兼容的 profile |
| `--adapter /work/my-evaluation/my_adapter.py` | 可选；在 `--` 前添加，发布用户自己的预测字段 |

工具不加载权重，也不替换模型控制、官方评分或仿真 tick。多 GPU 共用任务 ID、原命令带参数、SDK 与 benchmark 版本切换，见[项目接入细节](001-bench2drive/README.md#3-命令接入与多-gpu-任务)。

### 1.7 实时查看与历史回放

1. 在左侧“测评记录”选择任务；可搜索时间、模型、数据名称和数量，并筛选正式测评／调试测试。
2. 选择路线。顶部是导航、相机和现有 BEV；本车 GT 红框与模型预测分别表达。
3. 正在运行时点击 **“跟随实时”** 查看最新记录；拖动**动作时间轴**可查看已经记录的历史。
4. **相机视角滑条**只改变主相机，动作时刻和右侧 BEV 不变。
5. 用播放／暂停、上一步／下一步和倍速回放；支持 **0.5、0.75、1、1.25、1.5、2、2.5、5 倍速**。
6. 下方查看实际油门、刹车、转向、档位和官方指标；资源、模型轨迹、事件、帧来源和语言数据按需展开。

结束的任务从同一个页面重新选择即可回放，无需重新启动模型。尚未产生的动作不能提前查看；没有发布的预测、语言或 BEV 显示为缺失，不生成伪数据。

### 1.8 保存到 Windows／macOS

**整次任务交互回放：**

1. 等整次任务的所有 worker 结束，再点击顶部 **“保存离线包”**；运行中仍可在线实时查看和拖动历史。
2. 等待服务器生成完成，再点击 **“下载到本机”**；生成文件与浏览器保存是两个步骤。
3. Windows 对 ZIP 右键 → **“全部解压”**；macOS 双击 ZIP 解压。
4. 进入完整解压后的文件夹，打开 `index.html`。不要直接在压缩包里预览，也不要只复制这个 HTML。
5. 同目录中的 `task-data.js`、`scene.js`、其他脚本和图片必须保留，才能选择路线并拖动回放。

**当前路线的视频：**

1. 等当前路线结束，点击 **“导出视频”**。
2. 默认主相机＋BEV并列；按需勾选其他相机、导航、模型轨迹、动作。
3. 点击 **“按所选布局生成 MP4”**，等待完成，再点击 **“下载到本机”**。
4. 用本机播放器打开 MP4。MP4 是固定视频；动作滑条和路线切换属于 ZIP 回放页面。

在线查看要求服务器网页服务与 SSH 转发都在运行。完整下载 ZIP／MP4 后可以断开服务器。`Ctrl+S` 保存在线网页无法替代这两种导出。

若本机浏览器限制离线页面，可在**解压目录**使用本机 Python 静态服务；这是可选方式，仅此方式需要本机 Python：

| 本机系统 | 终端 A：保持运行 | 终端 B：打开页面 |
|---|---|---|
| Windows，已有可用 Python | `python -m http.server 29531 --bind 127.0.0.1` | `Start-Process "http://127.0.0.1:29531/"` |
| macOS，已有 Python 3 | `python3 -m http.server 29531 --bind 127.0.0.1` | `open "http://127.0.0.1:29531/"` |

此处是本机离线文件服务，**不需要 SSH、CARLA、模型、ffmpeg 或服务端 Python 环境**。应先 `cd` 到仅包含本次解压内容的目录，避免把其他本机文件放进服务范围。

### 1.9 按自己的需要调整

| 需求 | 调整示例 | 生效位置 |
|---|---|---|
| 本机 `29530` 已占用 | SSH 中改成 `-L 127.0.0.1:29531:127.0.0.1:29530`，打开 `http://127.0.0.1:29531/` | 只改本机，不重启服务器 |
| 服务器页面改为 `29630` | 配置 `service.port=29630`；SSH 目标改成 `127.0.0.1:29530:127.0.0.1:29630` | 服务器服务与 SSH 都需对应，详见项目 README |
| 保留最近 20 次，其余 48 小时后清缓存 | 左侧“存储与保留” → “缓存设置”：数量 `20`、小时 `48` | 保存后生效，按整个任务计算 |
| 提高图像采集质量 | 调整 `capture.image_hz`、`max_camera_width`、`jpeg_quality` | 新记录生效，旧图片不会重新变清楚 |
| 默认视频附带导航 | 配置 `video.include_world_map=true`，或导出弹窗勾选 | 后续生成的视频 |
| 换成其他 benchmark／CARLA 版本 | 增加 profile，核对其生命周期或接入 SDK，再使用 `--profile 新名称` | 不能仅修改显示名称就宣称兼容 |

完整 JSON 示例、`--config` 的位置、版本兼容和重启顺序见[配置与调整实例](001-bench2drive/README.md#2-配置文件与调整实例)。

### 1.10 常见问题

| 现象 | 检查方法 |
|---|---|
| 本机页面拒绝连接 | 先在服务器运行 `status`；再确认本机 SSH 转发窗口仍开着，浏览器端口与转发左侧端口一致 |
| SSH 报 `Address already in use` | 用 1.9 的本机 `29531` 示例，或使用已有的 VS Code 转发；不要停止未知进程 |
| SSH 正常登录但打开 `http://服务器IP:29530` 不通 | 服务只监听 loopback，请使用 SSH 转发后的本机地址 |
| 页面空白或显示旧样式 | 刷新当前服务页面；离线包在界面升级后需重新导出。确认 ZIP 已完整解压 |
| 页面没有新任务 | 确认真正执行模型的 worker 已用 `run -- 原命令` 接入；只启动网页不会自动采集其他进程 |
| “暂无 BEV／未发布轨迹” | 查看输入是否提供相应观测或预测；工具不会替模型补造 |
| 下载按钮尚未出现 | 等待导出完成；失败时查看页面提示和服务端日志 |
| 只想停止本机查看 | 在**本机转发终端**按 Ctrl+C；不会停止远端模型。不要在模型运行终端按 Ctrl+C |
| 要停止服务器网页 | 在服务器执行 `bash "$SHOW/b2d-show.sh" stop`；它只停网页，不停模型 |

服务日志、无代理 HTTP 检查、端口更改和导出文件位置见[项目排错说明](001-bench2drive/README.md#7-诊断与维护)。

## 2. 项目架构与运行边界

```text
E2E-AD-show/
├── README.md                    # 用户手册：安装、跨平台打开、接入、回放、保存
└── 001-bench2drive/
    ├── README.md                # 技术细节：模块、配置、接入协议、存储与排错
    ├── b2d-show.sh              # 统一 Linux 服务端命令入口
    ├── config/example.json      # 可移植配置模板；私有 default.json 不上传
    ├── b2d_show/                # 服务、任务、采集协议、记录与导出
    ├── web/                     # 浏览器界面；不加载模型
    ├── GPU-CPU-usage-record/     # 独立资源采样与展示
    ├── bootstrap/               # 仅当前测评子进程启用的观测引导
    ├── examples/user_adapter.py # 通用字段转换示例，默认无模型hook
    ├── tests/                   # 隔离协议与界面回归
    └── docs/                    # 接口、设计依据、历史验证证据与限制
```

模型工程负责模型、权重、预处理、控制器和官方命令；本工具负责接收记录、展示与导出。模型专属 adapter 保留在使用者工程中，模型名称只用作任务标签。

任务按 **SGT时间－模型－数据名称－计划数量** 命名，多 GPU worker 共享同一个 task-id；GT 与预测、运行结束与驾驶成功、部分结果与完整 benchmark 成绩分别展示。

## 3. 开发、验证与发布

模块职责、Tensor/JSON 接口和配置示例见[项目 README](001-bench2drive/README.md)，显示协议见[界面与通用接口](001-bench2drive/docs/界面与通用接口.md)。

```bash
cd 001-bench2drive
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
node tests/test_web_logic.js
```

协议回归不加载模型，不能代替真实官方路线测评。验证状态见[验收状态](001-bench2drive/docs/验收状态.md)。Windows/macOS 的命令入口已分开说明；未实际执行的操作系统或浏览器人工检查不作为已通过的实测结果。

发布包含工具源码、配置模板、文档和明确范围的历史验收证据；不上传模型权重、数据集、虚拟环境、逐帧缓存、服务器私有配置或当前任务状态。
