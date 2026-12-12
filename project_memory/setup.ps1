<#
.SYNOPSIS
Register this copy of project_memory in the project that contains it.
.PARAMETER PythonPath
Optional explicit path to a Python executable on this computer.
.PARAMETER ConfigOnly
Refresh the MCP configuration without initializing the database or skill snapshots.
#>
[CmdletBinding()]
param([string]$PythonPath, [string]$ExportTo, [switch]$ConfigOnly)

$ErrorActionPreference = 'Stop'

if ($ConfigOnly -and $ExportTo) { throw 'ConfigOnly cannot be used with ExportTo.' }

$embedded = Join-Path (Split-Path $PSScriptRoot -Parent) 'runtime/python/python.exe'
if (-not $PythonPath -and (Test-Path -LiteralPath $embedded -PathType Leaf)) {
    $PythonPath = $embedded
}
if (-not $PythonPath) {
    $candidate = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($candidate -and $candidate.Source -notlike '*\Microsoft\WindowsApps\python.exe') {
        $PythonPath = $candidate.Source
    }
}

if (-not $PythonPath) {
    foreach ($program in @(Get-Command pdftoppm.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $runtimeRoot = ($program.Source -split '\\dependencies\\', 2)[0]
        if ($runtimeRoot -notlike '*OpenAI.CodexPrimaryRuntime*') { continue }
        $candidate = Join-Path $runtimeRoot 'dependencies/python/python.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $PythonPath = $candidate
            break
        }
    }
}

if (-not $PythonPath -and (Get-Command Get-AppxPackage -ErrorAction SilentlyContinue)) {
    try {
        $runtimes = Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*' -ErrorAction Stop |
            Sort-Object Version -Descending
        foreach ($runtime in $runtimes) {
            $candidate = Join-Path $runtime.InstallLocation 'dependencies/python/python.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                $PythonPath = $candidate
                break
            }
        }
    } catch {
        Write-Verbose 'Unable to inspect the Windows package registration.'
    }
}

if (-not $PythonPath) {
    throw '需要 Python 3.12 或以上版本，请安装 Python 或指定 -PythonPath。'
}

$PythonPath = (Resolve-Path -LiteralPath $PythonPath).ProviderPath
$tag = & $PythonPath -B -c "import sys,platform; assert sys.version_info >= (3,12); print(sys.implementation.cache_tag+'-'+platform.machine())"
if ($LASTEXITCODE -ne 0) { throw 'Python 版本必须至少为 3.12。' }
$oldDeps = [Environment]::GetEnvironmentVariable('PROJECT_MEMORY_DEPS','Process')
try {
    [Environment]::SetEnvironmentVariable('PROJECT_MEMORY_DEPS',$null,'Process')
    if ($PythonPath -eq $embedded) {
        & $PythonPath -S -B -c "import mcp; from mcp.server import MCPServer; import tomlkit"
        if ($LASTEXITCODE -ne 0) {
            throw 'Embedded Python cannot load mcp or tomlkit. Extract the full portable ZIP including runtime\python\Lib\site-packages and python312._pth, or use -PythonPath with system Python 3.12+ and pip.'
        }
    } else {
        $probe = "import os,site;site.addsitedir(os.environ['PROJECT_MEMORY_DEPS']);from mcp.server import MCPServer;import tomlkit"
        $bundled = Join-Path $PSScriptRoot '.deps'
        foreach ($directory in @($bundled, (Join-Path $PSScriptRoot ('.deps-'+$tag)))) {
            $env:PROJECT_MEMORY_DEPS = $directory
            $diagnostic = & $PythonPath -S -B -c "import sys; sys.stderr=sys.stdout; $probe"
            if ($LASTEXITCODE -eq 0) { break }
            Write-Verbose ($diagnostic -join [Environment]::NewLine)
        }
        if ($LASTEXITCODE -ne 0) {
            & $PythonPath -m pip install --upgrade --target $env:PROJECT_MEMORY_DEPS -r (Join-Path $PSScriptRoot 'requirements.txt')
            if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查网络或使用适配的 Python 环境。' }
            & $PythonPath -S -B -c $probe
            if ($LASTEXITCODE -ne 0) { throw '依赖验证失败。' }
        }
        if ($env:PROJECT_MEMORY_DEPS -eq $bundled) { Remove-Item Env:PROJECT_MEMORY_DEPS }
    }
    & $PythonPath -S -B -X utf8 (Join-Path $PSScriptRoot 'setup_config.py')
    if ($LASTEXITCODE -ne 0) { throw 'MCP 配置失败。' }
    if ($ConfigOnly) { return }
    Push-Location (Split-Path $PSScriptRoot -Parent)
    try {
        $arguments = @('-S','-B','-X','utf8','-m','project_memory.bootstrap')
        if ($ExportTo) { $arguments += @('--export-to',$ExportTo) }
        & $PythonPath @arguments
        if ($LASTEXITCODE -ne 0) { throw '初始化或迁移验证失败。' }
    } finally { Pop-Location }
} finally {
    [Environment]::SetEnvironmentVariable('PROJECT_MEMORY_DEPS',$oldDeps,'Process')
}
