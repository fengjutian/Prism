param(
  [string]$Token = "sess_szfCLvQRUPjUokzYMQz0WVNUmR0QF-FIehrSnx7tjWg",
  [string]$Base = "http://127.0.0.1:5175",
  [int]$Port = 9226,
  [string]$Path = "/runs",
  [string]$Expr = "document.body.innerText.slice(0,500)",
  [int]$W = 1560,
  [int]$H = 900
)

$ErrorActionPreference = "Stop"
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$profile = "D:\github\open-agent-os\.tmp-edge-profile-eval"
if (Test-Path $profile) { Remove-Item -Recurse -Force $profile -ErrorAction SilentlyContinue }
Start-Process $edge -ArgumentList @(
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=$Port", "--user-data-dir=$profile",
  "--window-size=$W,$H", "about:blank"
) | Out-Null
Start-Sleep -Seconds 3

$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq "page" } | Select-Object -First 1
$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

$script:nextId = 0
$script:logs = @()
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
    if ($obj.method -eq "Runtime.consoleAPICalled" -or $obj.method -eq "Runtime.exceptionThrown") {
      $script:logs += $text
      continue
    }
    if ($obj.id -eq $myId) { return $obj }
  }
}

Send-Cdp "Page.enable" | Out-Null
Send-Cdp "Runtime.enable" | Out-Null
Send-Cdp "Page.navigate" @{ url = "$Base/login" } | Out-Null
Start-Sleep -Seconds 4
Send-Cdp "Runtime.evaluate" @{
  expression = "sessionStorage.setItem('agentPlatformAccessToken', '$Token'); location.href = '$Base$Path';"
} | Out-Null
Start-Sleep -Seconds 7

$r = Send-Cdp "Runtime.evaluate" @{ expression = $Expr; returnByValue = $true; awaitPromise = $true }
Write-Output "--- result ---"
Write-Output ($r.result.result.value)
if ($r.result.exceptionDetails) { Write-Output ("EX: " + ($r.result.exceptionDetails | ConvertTo-Json -Compress)) }
if ($script:logs.Count -gt 0) {
  Write-Output "--- console ---"
  foreach ($line in $script:logs) {
    $o = $line | ConvertFrom-Json
    if ($o.method -eq "Runtime.consoleAPICalled") {
      $vals = ($o.params.args | ForEach-Object { if ($null -ne $_.value) { $_.value } else { $_.description } }) -join " "
      Write-Output ("[" + $o.params.type + "] " + $vals)
    } else {
      Write-Output ("[exception] " + ($o.params.exceptionDetails | ConvertTo-Json -Compress -Depth 6))
    }
  }
}

$ws.Dispose()
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
  Where-Object { $_.CommandLine -like "*tmp-edge-profile-eval*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
