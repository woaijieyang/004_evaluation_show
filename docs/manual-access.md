# 手动安装与端口转发

已有5880部署时，优先使用[一键脚本](../launchers/template/README.md)。本页只在首次安装或需要手动操作时使用；服务器、本机终端的位置在每步中标明。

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

安装位置不是固定的。记下实际的 `SHOW` 和 `E2E_SHOW_PYTHON`；后续示例里的绝对路径都要换成自己的值。修改完整配置的方法见[项目配置说明](../001-bench2drive/README.md#2-配置文件与调整实例)。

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
