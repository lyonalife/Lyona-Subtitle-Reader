$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
Push-Location -LiteralPath $PSScriptRoot
try {
    & $compiler /nologo /codepage:65001 /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /win32manifest:Launcher.manifest /out:LyonaSubtitleReader.exe Launcher.cs
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}
