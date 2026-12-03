param(
  [string]$Token = "sess_szfCLvQRUPjUokzYMQz0WVNUmR0QF-FIehrSnx7tjWg",
  [string]$Base = "http://127.0.0.1:5175",
  [int]$Port = 9225,
  [string]$OutDir = "D:\github\open-agent-os\.tmp-shots"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$profile = "D:\github\open-agent-os\.tmp-edge-profile-runs"
if (Test-Path $profile) { Remove-Item -Recurse -Force $profile -ErrorAction SilentlyContinue }
Start-Process $edge -ArgumentList @(
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=$Port", "--user-data-dir=$profile",
  "--window-size=1560,900", "about:blank"
) | Out-Null
Start-Sleep -Seconds 3

$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq "page" } | Select-Object -First 1
if (-not $page) { throw "no page target" }
$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

$script:nextId = 0
function Send-Cdp {
  param([string]$Method, [hashtable]$Params = @{})
  $script:nextId++
  $myId = $script:nextId
  $json = @{ id = $myId; method = $Method; params = $Params } | ConvertTo-Json -Compress -Depth 12
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $seg = [System.ArraySegment[byte]]::new($bytes)
  $ws.SendAsync($seg, [Net.WebSockets.WebSocketMessageType]::Text, $true, [Threading.CancellationToken]::None).Wait()
  while ($true) {
    $ms = New-Object IO.MemoryStream
    $buf = New-Object byte[] 4194304
    do {
      $segIn = [System.ArraySegment[byte]]::new($buf)
      $res = $ws.ReceiveAsync($segIn, [Threading.CancellationToken]::None).Result
      $ms.Write($buf, 0, $res.Count)
    } while (-not $res.EndOfMessage)
    $text = [Text.Encoding]::UTF8.GetString($ms.ToArray())
    $obj = $text | ConvertFrom-Json
    if ($obj.id -eq $myId) { return $obj }
  }
}

Send-Cdp "Page.enable" | Out-Null
Send-Cdp "Runtime.enable" | Out-Null

Send-Cdp "Page.navigate" @{ url = "$Base/login" } | Out-Null
Start-Sleep -Seconds 4
Send-Cdp "Runtime.evaluate" @{
  expression = "sessionStorage.setItem('agentPlatformAccessToken', '$Token'); location.href = '$Base/runs';"
} | Out-Null
Start-Sleep -Seconds 7

function Shot {
  param([int]$w, [int]$h, [string]$name)
  Send-Cdp "Emulation.setDeviceMetricsOverride" @{
    width = $w; height = $h; deviceScaleFactor = 1; mobile = $false
  } | Out-Null
  Start-Sleep -Milliseconds 1200
  $shot = Send-Cdp "Page.captureScreenshot" @{ format = "png"; fromSurface = $true }
  $path = Join-Path $OutDir ($name + ".png")
  [IO.File]::WriteAllBytes($path, [Convert]::FromBase64String($shot.result.data))
  Write-Output "saved $path"
}

Shot 1560 900 "runs-1560"

# 点开第一行，看详情
Send-Cdp "Runtime.evaluate" @{ expression = "document.querySelector('.run-row')?.dispatchEvent(new MouseEvent('click',{bubbles:true}))" } | Out-Null
Start-Sleep -Seconds 3
Shot 1560 1400 "runs-detail-1560"

# 窄屏
Send-Cdp "Runtime.evaluate" @{ expression = "scrollTo(0,0)" } | Out-Null
Shot 900 900 "runs-900"

# 控制台错误
$errs = Send-Cdp "Runtime.evaluate" @{ expression = "JSON.stringify(window.__dshErrors||[])" }
Write-Output ("errors: " + $errs.result.result.value)

Send-Cdp "Emulation.clearDeviceMetricsOverride" | Out-Null
$ws.Dispose()
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
  Where-Object { $_.CommandLine -like "*tmp-edge-profile-runs*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
