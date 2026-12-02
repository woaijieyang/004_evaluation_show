@echo off
setlocal
chcp 65001 >nul

REM ===== 5880连接参数：以后适配只改下面几项 =====
set "SSH_TARGET=codex_server_JiaXiaosong_5880"
set "SSH_PORT=22"
set "LOCAL_PORT=29530"
set "REMOTE_PORT=29530"
REM 末尾加vl打开B2D-VL；不加参数仍为B2D。
if /I "%~1"=="vl" (
  set "LOCAL_PORT=29540"
  set "REMOTE_PORT=29540"
)
REM SSH_KEY留空：使用本机已有的SSH配置或agent。
set "SSH_KEY="
REM ===========================================================

where ssh.exe >nul 2>&1
if errorlevel 1 (
  echo 未找到ssh，请先安装Windows的OpenSSH客户端。
  pause
  exit /b 1
)
echo 正在连接 %SSH_TARGET%，如有认证提示请在本窗口完成。
echo 页面：http://127.0.0.1:%LOCAL_PORT%/ ；保持本窗口打开，Ctrl+C结束本次转发。

REM 浏览器等健康检查通过后才打开；SSH退出时清理本脚本的等待任务。
powershell.exe -NoProfile -Command ^
 "$ErrorActionPreference='Stop'; $url='http://127.0.0.1:'+$env:LOCAL_PORT+'/';" ^
 "$probe={param($u) try{$q=[Net.HttpWebRequest]::Create($u+'api/health');$q.Proxy=$null;$q.Timeout=1000;$q.ReadWriteTimeout=1000;$r=$q.GetResponse();try{$s=New-Object IO.StreamReader($r.GetResponseStream());$d=$s.ReadToEnd()|ConvertFrom-Json;return ($d.service -eq 'E2E-AD-show')}finally{$r.Close()}}catch{return $false}};" ^
 "if(& $probe $url){Write-Host '本机此端口已有可用的E2E-AD页面，直接打开；原转发窗口需保持运行。';Start-Process $url;exit 0};" ^
 "$job=Start-Job -ArgumentList @($url,$probe.ToString()) -ScriptBlock {param($u,$code) $check=[scriptblock]::Create($code);for($i=0;$i -lt 300;$i++){if(& $check $u){Start-Process $u;Write-Output '浏览器已打开。';return};Start-Sleep -Seconds 1};Write-Output ('等待页面超时，请确认服务器脚本已启动，或手动打开 '+$u)};" ^
 "$rc=1;try{$a=@('-N','-T','-p',$env:SSH_PORT,'-o','ExitOnForwardFailure=yes','-o','ConnectTimeout=15','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-L',('127.0.0.1:'+$env:LOCAL_PORT+':127.0.0.1:'+$env:REMOTE_PORT));if($env:SSH_KEY){$a+=@('-i',$env:SSH_KEY)}; $a+=$env:SSH_TARGET;$failures=0;while($true){$watch=[Diagnostics.Stopwatch]::StartNew();& ssh.exe @a;$rc=$LASTEXITCODE;if($rc -eq 0 -or $rc -eq 130 -or $rc -eq -1073741510){break};if($watch.Elapsed.TotalSeconds -ge 30){$failures=0};$failures++;if($failures -ge 3){break};Write-Host ('SSH异常退出 '+$rc+'，3秒后重连，第 '+$failures+'/3 次');Start-Sleep -Seconds 3}}finally{Stop-Job $job -ErrorAction SilentlyContinue;Receive-Job $job -ErrorAction Continue;Remove-Job $job -Force};exit $rc"

set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo 转发已退出。若端口占用，把文件开头LOCAL_PORT改成29531；认证失败则先确认普通ssh能登录。
  pause
)
exit /b %RC%
