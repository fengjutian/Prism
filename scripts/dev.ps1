#!/usr/bin/env pwsh
# 统一启动脚本（Windows）。
# 用法：.\scripts\dev.ps1 [--executor] [--backend-port 8000] ...
#
# 本脚本只负责挑一个「Python 3.12+」解释器，真正的启动逻辑在 scripts/dev.py。
# 挑选顺序（逐个校验版本，命中第一个 3.12+ 即止）：
#   1. $env:OAOS_PYTHON —— 硬覆盖，指定了就必须可用，否则直接报错
#   2. $env:PYTHON —— 软优先，可用的前提下排在最前
#   3. backend\.venv\Scripts\python.exe —— 仓库自带的虚拟环境
#   4. PATH 上的 python3.12 / python3.13 / python3.14
#   5. py -3.12 / py -3.13 / py -3.14 —— Windows Python Launcher
#   6. PATH 上的 python / python3
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = "Stop"
if ($null -eq $Rest) { $Rest = @() }

function Resolve-InterpreterPath {
    # 把「解释器名字或路径」解析成可执行文件的绝对路径；找不到返回 $null。
    param([string]$Name)
    if (-not $Name) { return $null }
    if (Test-Path -LiteralPath $Name) {
        return (Resolve-Path -LiteralPath $Name).Path
    }
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) { return $null }
    if ($cmd -is [System.Management.Automation.ApplicationInfo]) { return $cmd.Source }
    if ($cmd.Path) { return $cmd.Path }
    return $cmd.Source
}

function Get-PythonVersion {
    # 返回版本号整数（312 表示 3.12）；解释器缺失或起不来时返回 0。
    param([string]$Exe, [string[]]$Prefix = @())
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $Exe @Prefix -c "import sys; print(sys.version_info[0] * 100 + sys.version_info[1])" 2>$null
        if ($LASTEXITCODE -ne 0) { return 0 }
    } catch {
        return 0
    } finally {
        $ErrorActionPreference = $previous
    }
    $line = $out | Select-Object -Last 1
    if ($null -eq $line) { return 0 }
    $version = 0
    if (-not [int]::TryParse(([string]$line).Trim(), [ref]$version)) { return 0 }
    return $version
}

$selected = $null
$selectedVersion = 0

# ---------------------------------------------------------------------------
# 1) 硬覆盖：$env:OAOS_PYTHON
# ---------------------------------------------------------------------------
$override = $env:OAOS_PYTHON
if ($override) {
    $resolved = Resolve-InterpreterPath $override
    if (-not $resolved) {
        throw "OAOS_PYTHON 指定的解释器不存在：$override"
    }
    $version = Get-PythonVersion -Exe $resolved
    if ($version -lt 312) {
        $found = "无法启动"
        if ($version -gt 0) {
            $found = "{0}.{1}" -f [math]::Floor($version / 100), ($version % 100)
        }
        throw "OAOS_PYTHON 指定的解释器版本过低（需要 3.12+）：$resolved（当前 $found）"
    }
    $selected = [pscustomobject]@{ Exe = $resolved; Prefix = @() }
    $selectedVersion = $version
}

# ---------------------------------------------------------------------------
# 2) 候选列表：软优先 → 仓库 venv → PATH 上的带版本号命令 → py 启动器 → 裸 python
# ---------------------------------------------------------------------------
if ($null -eq $selected) {
    $candidates = @()

    if ($env:PYTHON) {
        $resolved = Resolve-InterpreterPath $env:PYTHON
        if ($resolved) {
            $candidates += [pscustomobject]@{ Exe = $resolved; Prefix = @() }
        }
    }

    $venvPython = Join-Path (Split-Path -Parent $PSScriptRoot) "backend\.venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $candidates += [pscustomobject]@{ Exe = (Resolve-Path -LiteralPath $venvPython).Path; Prefix = @() }
    }

    foreach ($tag in @("python3.12", "python3.13", "python3.14")) {
        $resolved = Resolve-InterpreterPath $tag
        if ($resolved) {
            $candidates += [pscustomobject]@{ Exe = $resolved; Prefix = @() }
        }
    }

    $py = Resolve-InterpreterPath "py"
    if ($py) {
        foreach ($ver in @("3.12", "3.13", "3.14")) {
            $candidates += [pscustomobject]@{ Exe = $py; Prefix = @("-$ver") }
        }
    }

    foreach ($tag in @("python", "python3")) {
        $resolved = Resolve-InterpreterPath $tag
        if ($resolved) {
            $candidates += [pscustomobject]@{ Exe = $resolved; Prefix = @() }
        }
    }

    $tried = @()
    foreach ($candidate in $candidates) {
        $version = Get-PythonVersion -Exe $candidate.Exe -Prefix $candidate.Prefix
        $label = ((@($candidate.Prefix) + @($candidate.Exe)) -join " ")
        if ($version -ge 312) {
            $selected = $candidate
            $selectedVersion = $version
            break
        }
        if ($version -gt 0) {
            $tried += ("{0}（{1}.{2}）" -f $label, [math]::Floor($version / 100), ($version % 100))
        } else {
            $tried += ("{0}（不可用）" -f $label)
        }
    }

    if ($null -eq $selected) {
        $detail = ""
        if ($tried.Count -gt 0) {
            $detail = "`n已尝试：" + ($tried -join "；")
        }
        throw ("找不到 Python 3.12+ 解释器。请安装 Python 3.12 或更高版本并加入 PATH，" +
            "或用 `$env:OAOS_PYTHON 指定解释器路径。" + $detail)
    }
}

$versionText = "{0}.{1}" -f [math]::Floor($selectedVersion / 100), ($selectedVersion % 100)
$exe = $selected.Exe
$prefix = @()
if ($selected.Prefix) { $prefix = @($selected.Prefix) }

Write-Host ("[dev.ps1] 使用 Python {0}：{1}" -f $versionText, $exe)

# 子进程往 stderr 写日志（uvicorn / vite 都会），别让 PowerShell 把它当成错误中断脚本。
$ErrorActionPreference = "Continue"
& $exe @prefix (Join-Path $PSScriptRoot "dev.py") @Rest
if ($null -eq $LASTEXITCODE) { exit 1 }
exit $LASTEXITCODE
