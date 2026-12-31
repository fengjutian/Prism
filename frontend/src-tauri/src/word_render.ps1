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
    if ([type]::GetTypeFromProgID('Excel.Application')) { $found += 'excel' }
    if ([type]::GetTypeFromProgID('PowerPoint.Application')) { $found += 'powerpoint' }
    if ([type]::GetTypeFromProgID('Visio.InvisibleApp')) { $found += 'visio' }
    [IO.File]::WriteAllLines((Join-Path $root 'engines.txt'),[string[]]$found,[Text.Encoding]::ASCII)
    exit 0
}
$parts = @{docx='word/document.xml'; xlsx='xl/workbook.xml'; pptx='ppt/presentation.xml'; vsdx='visio/document.xml'}
$extension = 'docx'
if ($mode -in 'xlsx','pptx','vsdx') {
    $extension = $mode
    $source = Join-Path $root ('draft.' + $extension)
    $ids = @{xlsx='Excel.Application'; pptx='PowerPoint.Application'; vsdx='Visio.InvisibleApp'}
    $native = [type]::GetTypeFromProgID($ids[$extension])
    if (!$native) {
        if ($lo) { $mode = 'libre' }
        else { throw 'NO_ENGINE' }
    }
} elseif ($mode -notin 'word','wps','libre') { throw 'INVALID_ENGINE' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($source)
try {
    if (!$zip.GetEntry($parts[$extension]) -or !$zip.GetEntry('[Content_Types].xml') -or $zip.Entries.Count -gt 2000) { throw 'INVALID_DOCX' }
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
if ($mode -in 'xlsx','pptx','vsdx') {
    $app = [Activator]::CreateInstance($native)
    $doc = $null
    $owned = $false
    try {
        $collection = switch ($mode) { 'xlsx' {'Workbooks'} 'pptx' {'Presentations'} 'vsdx' {'Documents'} }
        if ($app.$collection.Count -or $app.Visible) { throw 'IN_USE' }
        $owned = $true
        if ($mode -eq 'vsdx') {
            # Read only, hidden, no macros, no workspace or data refresh.
            $doc = $app.Documents.OpenEx($source, 2 + 8 + 64 + 128 + 256 + 1024)
            $doc.ExportAsFixedFormat(1,$target,1,0)
        } else {
            $app.AutomationSecurity = 3
            if ($mode -eq 'xlsx') {
                $app.DisplayAlerts = $false
                $app.EnableEvents = $false
                $doc = $app.Workbooks.Open($source,0,$true)
                $doc.ExportAsFixedFormat(0,$target)
            } else {
                $app.DisplayAlerts = 1
                $doc = $app.Presentations.Open($source,-1,0,0)
                $doc.SaveAs($target,32)
            }
        }
    } finally {
        try {
            if ($doc) {
                if ($mode -eq 'xlsx') { $doc.Close($false) } else { $doc.Close() }
                [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc)
            }
        } finally {
            if ($owned -and !$app.$collection.Count) { $app.Quit() }
            [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
        }
    }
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
    if ($mode -eq 'word') {
        # ExportAsFixedFormat can hang in the print subsystem. Read Word's paginated
        # page images directly. PWR1 = count:u32, then width/height:f64 (pt),
        # size:u32 and JPEG bytes per page, all little endian.
        $doc.ActiveWindow.View.Type = 3
        $doc.Repaginate()
        $pages = $doc.ActiveWindow.Panes.Item(1).Pages
        if ($pages.Count -lt 1 -or $pages.Count -gt 500) { throw 'PAGE_LIMIT' }
        Add-Type -AssemblyName System.Drawing
        $writer = [IO.BinaryWriter]::new([IO.File]::Create((Join-Path $root 'pages.bin')))
        try {
            $writer.Write([Text.Encoding]::ASCII.GetBytes('PWR1'))
            $writer.Write([int]$pages.Count)
            for ($i=1; $i -le $pages.Count; $i++) {
                $page = $pages.Item($i)
                $width = [double]$page.Width
                $height = [double]$page.Height
                if ($width -le 0 -or $height -le 0) { throw 'PAGE_SIZE' }
                $scale = [Math]::Min(2.5, 3600 / [Math]::Max($width,$height))
                $emf = [IO.MemoryStream]::new([byte[]]$page.EnhMetaFileBits)
                $art = [Drawing.Imaging.Metafile]::new($emf)
                $bitmap = [Drawing.Bitmap]::new([int]($width*$scale),[int]($height*$scale))
                $graphics = [Drawing.Graphics]::FromImage($bitmap)
                $jpeg = [IO.MemoryStream]::new()
                try {
                    $graphics.Clear([Drawing.Color]::White)
                    $graphics.DrawImage($art,0,0,$bitmap.Width,$bitmap.Height)
                    $bitmap.Save($jpeg,[Drawing.Imaging.ImageFormat]::Jpeg)
                    $writer.Write($width)
                    $writer.Write($height)
                    $writer.Write([int]$jpeg.Length)
                    $writer.Write($jpeg.ToArray())
                    if ($writer.BaseStream.Length -gt 128MB) { throw 'SIZE_LIMIT' }
                } finally {
                    $graphics.Dispose()
                    $bitmap.Dispose()
                    $jpeg.Dispose()
                    $art.Dispose()
                    $emf.Dispose()
                }
            }
        } finally { $writer.Dispose() }
    } else {
        $doc.ExportAsFixedFormat($target,17)
    }
} finally {
    try {
        if ($doc) { $doc.Close(0); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc) }
    } finally {
        if ($owned -and !$app.Documents.Count) { $app.Quit(0) }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
    }
}
