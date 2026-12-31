$ErrorActionPreference = 'Stop'
$mode = $env:PRISM_DOC_ENGINE
$root = (Get-Location).ProviderPath
$source = Join-Path $root 'draft.docx'
$target = Join-Path $root 'draft.pdf'
$lo = @($env:ProgramFiles, [Environment]::GetEnvironmentVariable('ProgramFiles(x86)'), $env:ProgramW6432) |
    Where-Object { $_ } | ForEach-Object { Join-Path $_ 'LibreOffice\program\soffice.com' } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (!$lo) {
    $lo = (Get-Command soffice.com -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
}
$word = [type]::GetTypeFromProgID('Word.Application')
$wps = [type]::GetTypeFromProgID('KWPS.Application')
if (!$wps) { $wps = [type]::GetTypeFromProgID('WPS.Application') }
if ($mode -eq 'detect') {
    $found = @()
    if ($word) { $found += 'word' }
    if ($wps) { $found += 'wps' }
    if ($lo) { $found += 'libre' }
    [IO.File]::WriteAllLines((Join-Path $root 'engines.txt'),[string[]]$found,[Text.Encoding]::ASCII)
    exit 0
}
if ($mode -notin 'word','wps','libre') { throw 'INVALID_ENGINE' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($source)
try {
    if (!$zip.GetEntry('word/document.xml') -or !$zip.GetEntry('[Content_Types].xml') -or $zip.Entries.Count -gt 2000) { throw 'INVALID_DOCX' }
    $size = 0L
    foreach ($entry in $zip.Entries) {
        $size += $entry.Length
        if ($size -gt 32MB -or $entry.FullName -match 'vbaProject|activeX|externalLinks|connections\.xml|(^|/)\.\./') { throw 'UNSUPPORTED' }
        if ($entry.FullName -match 'embeddings/' -and $entry.FullName -notmatch '^word/embeddings/PrismData[0-9]+\.xlsx$') { throw 'UNSUPPORTED' }
        if ($entry.FullName -match '\.(xml|rels)$') {
            $reader = [IO.StreamReader]::new($entry.Open())
            try { $xml = $reader.ReadToEnd() } finally { $reader.Dispose() }
            if ($xml -match 'TargetMode\s*=\s*["'']External|<!DOCTYPE|<!ENTITY|macroEnabled|DDEAUTO|INCLUDETEXT|INCLUDEPICTURE|file://|:oleObject\b|:altChunk\b') { throw 'UNSUPPORTED' }
        }
    }
} finally { $zip.Dispose() }
if ($mode -eq 'libre') {
    if (!$lo) { throw 'NO_LIBRE' }
    $profile = [uri]::new((Join-Path $root 'profile')).AbsoluteUri
    & $lo "-env:UserInstallation=$profile" --headless --norestore --convert-to pdf --outdir $root $source | Out-Null
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $target)) { throw 'NO_PDF' }
    exit 0
}
$com = if ($mode -eq 'word') { $word } else { $wps }
if (!$com) { throw 'NO_COM' }
$app = [Activator]::CreateInstance($com)
$owned = $false
$doc = $null
try {
    if ($app.Documents.Count -or $app.Visible) { throw 'IN_USE' }
    $owned = $true
    $app.AutomationSecurity = 3
    $app.DisplayAlerts = 0
    $doc = $app.Documents.Open($source,$false,$true,$false)
    $doc.ExportAsFixedFormat($target,17)
} finally {
    try {
        if ($doc) { $doc.Close(0); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc) }
    } finally {
        if ($owned -and !$app.Documents.Count) { $app.Quit(0) }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
    }
}
