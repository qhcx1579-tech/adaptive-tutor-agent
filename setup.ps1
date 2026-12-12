<# Initialize this project on the current Windows computer. #>
[CmdletBinding()]
param([string]$PythonPath, [string]$ExportTo, [switch]$ConfigOnly)

$ErrorActionPreference = 'Stop'
if (-not $PythonPath) {
    $embedded = Join-Path $PSScriptRoot 'runtime/python/python.exe'
    $bundledDependencies = Join-Path $PSScriptRoot 'project_memory/.deps/mcp'
    if ((Test-Path -LiteralPath $embedded -PathType Leaf) -and
        (Test-Path -LiteralPath $bundledDependencies -PathType Container)) {
        $PSBoundParameters['PythonPath'] = $embedded
    }
}
& (Join-Path $PSScriptRoot 'project_memory/setup.ps1') @PSBoundParameters
