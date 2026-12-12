<# Initialize this project on the current Windows computer. #>
[CmdletBinding()]
param([string]$PythonPath, [string]$ExportTo, [switch]$ConfigOnly)

$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'project_memory/setup.ps1') @PSBoundParameters
