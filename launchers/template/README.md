# 一键打开5880测评页面

## 1. 本次实验：照着这两步用

| 在哪里运行 | 文件 | 作用 |
|---|---|---|
| 5880服务器 | [start_server_5880.sh](start_server_5880.sh) | 已配置真实路径，启动或复用服务器网页服务 |
| Windows本机 | [open_show_windows.cmd](open_show_windows.cmd) | 已配置5880 SSH别名，自动转发并打开浏览器 |
| macOS本机 | [open_show_macos.sh](open_show_macos.sh) | 已填写5880用户/IP，按这台Mac的SSH认证配置连接 |

**第一步：在5880的远程终端运行，一次即可。**

```bash
bash /shareNFS_40/24_ZhangXin/E2E-AD-show/launchers/template/start_server_5880.sh
```

也可以先输入 `bash `，把远程资源管理器中的这个脚本拖入终端，再按回车。该脚本不是路径模板，不用编辑；它使用已部署的Python和配置。它只启动网页，不会重跑模型或CARLA。

**第二步：在自己电脑运行对应脚本。**

- **Windows：** 双击 `open_show_windows.cmd`；或在PowerShell先输入 `& `，拖入该文件，再按回车。
- **macOS：** Terminal先输入 `bash `，拖入 `open_show_macos.sh`，再按回车。

按提示完成SSH认证，脚本会等页面就绪后自动打开 **http://127.0.0.1:29530/**。**保持转发窗口打开**；Ctrl+C或关闭它只结束本机转发，不停止服务器上的测评。重复运行时，若本机该端口已有E2E-AD页面，会直接打开已有页面。

窗口运行期间，SSH异常退出会等待3秒重连；连续短连接失败最多尝试3次，长时间正常连接后的断开重新计数。手动Ctrl+C或关闭窗口结束本机转发，脚本不安装后台服务。认证错误仍需用户修正，不会保存密码。

**本次 B2D-VL 页面：三个脚本均在末尾加 `vl`，端口自动改为 29540。**

```bash
# 5880 服务器
bash /shareNFS_40/24_ZhangXin/E2E-AD-show/launchers/template/start_server_5880.sh vl
# macOS 本机
bash ./open_show_macos.sh vl
```

```powershell
# Windows 本机 PowerShell；也可输入 & 后拖入文件，末尾加 vl
& .\open_show_windows.cmd vl
```

不加参数仍查看 B2D 的 29530。若同时打开两套页面，分别运行两次本机脚本并保持各自窗口开启。

Windows示例沿用本机已有的 `codex_server_JiaXiaosong_5880` 别名；没有这个别名的电脑，可以把 `SSH_TARGET` 改为 `24_zhangxin@10.176.42.47`。Mac已填这个地址，但仍需在这台Mac上有有效的SSH登录方式；脚本不附带、复制或保存任何密钥/密码。

服务器终端不能替Windows/Mac创建本机端口，转发需要在本机发起。把本机文件拖入SSH终端也不会自动上传，所以服务器端请使用第一步的远端路径。

## 2. 换服务器时，只改文件开头

| 字段 | 本次值 | 以后怎样改 |
|---|---|---|
| `SSH_TARGET` | Windows为已有别名；Mac为 `24_zhangxin@10.176.42.47` | 改为新服务器的 `用户名@IP` 或本机SSH别名 |
| `SSH_PORT` | `22` | 改为实际SSH端口；5880是服务器名称，不是端口 |
| `LOCAL_PORT` | `29530` | 本机被占用或要同时看另一台服务器时，改为 `29531` 等空闲端口 |
| `REMOTE_PORT` | `29530` | 必须等于新服务器网页配置的 `service.port` |
| `SSH_KEY` | 空 | 默认使用本机已有SSH配置/agent；确有需要再填写这台电脑的私钥路径 |

例如新服务器是 `alice@10.0.0.8`，网页端口 `29630`，本机使用 `29531`：

```text
SSH_TARGET = alice@10.0.0.8
SSH_PORT   = 22
LOCAL_PORT = 29531
REMOTE_PORT= 29630
```

这些是字段对应关系。实际编辑时保留原文件语法：Windows写 `set "LOCAL_PORT=29531"`，Mac写 `LOCAL_PORT=29531`；浏览器地址自动变成 **http://127.0.0.1:29531/**，不用再改一遍URL。

新服务器还要有自己的网页服务。5880的 `start_server_5880.sh` 保留原样；如需适配另一台Linux服务器，复制一份，再改其中的 `ROOT`、环境启用脚本、`E2E_SHOW_PYTHON` 和 `SHOW/CONFIG` 路径。

## 3. 连不上时，只查三件事

1. 普通 `ssh 目标地址` 是否能正常登录；本机是否能访问该服务器网络。
2. 服务器是否已经运行第一步，网页端口是否与 `REMOTE_PORT` 一致。
3. 本机端口是否占用；若占用，把 `LOCAL_PORT` 改为 `29531`。若需要看不同服务器，也使用不同的本机端口。

Windows需有OpenSSH客户端和PowerShell；Mac使用已有ssh/curl/open。脚本不会修改SSH配置、安装软件或停止其他进程。详细回放、导出和配置见[根用户手册](https://github.com/woaijieyang/004_evaluation_show/blob/002-E2E-AD-carLA/README.md#1-用户使用手册)与[项目说明](https://github.com/woaijieyang/004_evaluation_show/blob/002-E2E-AD-carLA/001-bench2drive/README.md)。

## 4. 本机代理与直连检查

一键脚本的健康检查直接连接 `127.0.0.1`，不经过 HTTP 代理，也不修改系统代理。
其他终端命令可能沿用 `HTTP_PROXY` 等设置；它们返回 `502` 时，先在本机检查直连：

```powershell
# Windows：检查本次 B2D-VL 页面；普通 B2D 将 29540 改成 29530。
curl.exe --noproxy "*" --max-time 8 http://127.0.0.1:29540/api/health
```

macOS 使用同一命令，将 `curl.exe` 改为 `curl`。
返回 JSON 中的 `service: E2E-AD-show` 表示当前网页服务可达，不能单凭它判断模型是否在运行。
若直连成功、浏览器仍报 `502`，检查浏览器或代理工具对 `127.0.0.1`、`localhost` 的直连规则；
若直连也失败，再核对上面的 SSH、服务器网页服务和端口三项。不要仅凭一次代理请求失败就重启测评。
