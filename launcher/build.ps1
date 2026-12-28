[CmdletBinding()]
param(
    [string]$OutputPath = (Join-Path (Split-Path $PSScriptRoot -Parent) '澄选.exe')
)

$ErrorActionPreference='Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
Add-Type -AssemblyName System.Drawing

function New-IconFrame([int]$size) {
    $bitmap = [System.Drawing.Bitmap]::new($size,$size,[System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bitmap)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.CompositingMode = [System.Drawing.Drawing2D.CompositingMode]::SourceOver
    $g.Clear([System.Drawing.Color]::Transparent)
    $scale = $size / 64.0
    $plate = [System.Drawing.Drawing2D.GraphicsPath]::new()
    $plate.AddArc([float](0*$scale),[float](0*$scale),[float](24*$scale),[float](24*$scale),180,90)
    $plate.AddArc([float](40*$scale),[float](0*$scale),[float](24*$scale),[float](24*$scale),270,90)
    $plate.AddArc([float](40*$scale),[float](40*$scale),[float](24*$scale),[float](24*$scale),0,90)
    $plate.AddArc([float](0*$scale),[float](40*$scale),[float](24*$scale),[float](24*$scale),90,90)
    $plate.CloseFigure()
    $blue=[System.Drawing.SolidBrush]::new([System.Drawing.Color]::FromArgb(25,75,193))
    $light=[System.Drawing.SolidBrush]::new([System.Drawing.Color]::FromArgb(146,201,255))
    $g.FillPath($blue,$plate)
    $g.FillEllipse($light,[float](39*$scale),[float](10*$scale),[float](13*$scale),[float](13*$scale))
    $pen = [System.Drawing.Pen]::new([System.Drawing.Color]::White,[float](6*$scale))
    $pen.LineJoin=[System.Drawing.Drawing2D.LineJoin]::Round
    $g.DrawArc($pen,[float](12*$scale),[float](15*$scale),[float](36*$scale),[float](36*$scale),44,218)
    $points=[System.Drawing.PointF[]]@(
        [System.Drawing.PointF]::new([float](23*$scale),[float](30*$scale)),
        [System.Drawing.PointF]::new([float](31*$scale),[float](38*$scale)),
        [System.Drawing.PointF]::new([float](53*$scale),[float](17*$scale))
    )
    $g.DrawLines($pen,$points)
    $plate.Dispose();$blue.Dispose();$light.Dispose();$pen.Dispose();$g.Dispose()
    $stream=[IO.MemoryStream]::new()
    try { $bitmap.Save($stream,[System.Drawing.Imaging.ImageFormat]::Png); return $stream.ToArray() }
    finally { $stream.Dispose();$bitmap.Dispose() }
}

# An ICO can contain PNG-compressed 32-bit ARGB frames.  Keeping all standard
# shell sizes avoids Windows scaling a single low-resolution frame on HiDPI.
$sizes=@(16,24,32,48,64,128,256)
$frames=@{}
foreach($size in $sizes){$frames[$size]=New-IconFrame $size}
$iconPath=Join-Path $PSScriptRoot 'app.ico'
$file=[IO.File]::Create($iconPath)
try {
    $writer=[IO.BinaryWriter]::new($file)
    $writer.Write([UInt16]0);$writer.Write([UInt16]1);$writer.Write([UInt16]$sizes.Count)
    $offset=6 + (16*$sizes.Count)
    foreach($size in $sizes) {
        $data=$frames[$size]
        $writer.Write([byte]$(if($size -ge 256){0}else{$size}))
        $writer.Write([byte]$(if($size -ge 256){0}else{$size}))
        $writer.Write([byte]0);$writer.Write([byte]0)
        $writer.Write([UInt16]1);$writer.Write([UInt16]32)
        $writer.Write([UInt32]$data.Length);$writer.Write([UInt32]$offset)
        $offset += $data.Length
    }
    foreach($size in $sizes){$writer.Write([byte[]]$frames[$size])}
    $writer.Flush();$writer.Dispose()
} finally {$file.Dispose()}

$resolvedOutput=[IO.Path]::GetFullPath($OutputPath)
$outputDir=Split-Path $resolvedOutput -Parent
if(!(Test-Path -LiteralPath $outputDir)){New-Item -ItemType Directory -Path $outputDir | Out-Null}
$csc=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:winexe /codepage:65001 /optimize+ /platform:x64 /win32icon:$iconPath /win32manifest:launcher\app.manifest /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /out:$resolvedOutput launcher\Launcher.cs
if($LASTEXITCODE -ne 0){throw "Build failed"}
