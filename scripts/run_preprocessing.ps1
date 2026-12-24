# run_preprocessing.ps1
# PowerShell 7+ (Core). Coordinates bookmark staging and embedding precompute.

<#
.SYNOPSIS
  Bookmark Assistant preprocessing pipeline (PowerShell 7+)
  - Copies Chrome Bookmarks -> data/Bookmarks
  - Generates embeddings -> ChromaDB

.PARAMETER Force
  Forces re-indexing even if no changes are detected.

.PARAMETER LogTimestamp
  Optional shared timestamp for both PowerShell and Python logs.
#>

param(
    [switch]$Force,    
    [switch]$emitArtifact,
    [string]$LogTimestamp = $(Get-Date -Format 'yyyyMMdd_HHmmss')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# ------------------------------------------------------------
# Encoding and console setup
# ------------------------------------------------------------
function Set-Utf8Console {
    # Keep PowerShell and child Python processes on UTF-8 to avoid mangled log output.
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = $utf8NoBom
    $script:OutputEncoding = $utf8NoBom

    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'

    try { chcp 65001 > $null } catch { }

    if ($PSVersionTable.PSVersion.Major -ge 7) {
        $PSStyle.OutputRendering = 'Host'
    }
}

function Ensure-Directory {
    param([Parameter(Mandatory)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path | Out-Null
    }
}

# ------------------------------------------------------------
# Console output helpers
# ------------------------------------------------------------
function Write-Info {
    param(
        [Parameter(Mandatory)][string]$Emoji,
        [Parameter(Mandatory)][string]$Message
    )

    Write-Host "$Emoji [INFO] $Message"
}

function Write-Stage {
    param(
        [Parameter(Mandatory)][string]$Emoji,
        [Parameter(Mandatory)][string]$Message
    )

    Write-Host "$Emoji $Message" -ForegroundColor Cyan
}

function Write-Success {
    param(
        [Parameter(Mandatory)][string]$Emoji,
        [Parameter(Mandatory)][string]$Message
    )

    Write-Host "$Emoji $Message" -ForegroundColor Green
}

function Write-ErrorMsg {
    param([Parameter(Mandatory)][string]$Message)

    Write-Host "❌ $Message" -ForegroundColor Red
}

function Format-Elapsed {
    param([Parameter(Mandatory)][timespan]$Elapsed)

    return $Elapsed.ToString('hh\:mm\:ss\.fff')
}

# ------------------------------------------------------------
# Cleanup and output shaping
# ------------------------------------------------------------
function Stop-ActiveTranscript {
    try {
        Stop-Transcript | Out-Null
    } catch {
        # Ignore "transcription has not been started" during cleanup.
    }
}

function Write-NonEmptyLines {
    param([AllowNull()][object[]]$Lines)

    foreach ($line in $Lines) {
        $text = if ($null -eq $line) { '' } else { $line.ToString() }
        if (-not [string]::IsNullOrWhiteSpace($text)) {
            Write-Host ($text.TrimEnd())
        }
    }
}

# ------------------------------------------------------------
# Python stage execution
# ------------------------------------------------------------
function Invoke-CondaPythonModule {
    param(
        [Parameter(Mandatory)][string]$CondaExe,
        [Parameter(Mandatory)][string]$EnvironmentName,
        [Parameter(Mandatory)][string]$ModuleName,
        [string[]]$Arguments = @()
    )

    # Run the module once and capture combined stdout/stderr so the wrapper controls console output.
    $output = & $CondaExe run -n $EnvironmentName python -m $ModuleName @Arguments 2>&1
    $exitCode = $LASTEXITCODE

    Write-NonEmptyLines -Lines $output

    return @{
        Output   = $output
        ExitCode = $exitCode
    }
}

function Invoke-PipelineStage {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$ModuleName,
        [Parameter(Mandatory)][string]$CondaExe,
        [Parameter(Mandatory)][string]$EnvironmentName,
        [string[]]$Arguments = @(),
        [string]$LogBanner = '0',
        [string]$LogToConsole = '0'
    )

    # These env vars are read by core/logging_setup.py inside the Python modules.
    $env:LOG_BANNER = $LogBanner
    $env:LOG_TO_CONSOLE = $LogToConsole

    Write-Stage "▶" "$Name ($ModuleName) ..."
    $stageStart = Get-Date

    $result = Invoke-CondaPythonModule -CondaExe $CondaExe -EnvironmentName $EnvironmentName -ModuleName $ModuleName -Arguments $Arguments

    if ($result.ExitCode -ne 0) {
        throw "$ModuleName failed with exit code $($result.ExitCode)"
    }

    $elapsed = (Get-Date) - $stageStart
    Write-Success "✔" "$Name ($ModuleName) completed in $(Format-Elapsed $elapsed)"
}

# ------------------------------------------------------------
# Log presentation
# ------------------------------------------------------------
function Show-LogTail {
    param(
        [Parameter(Mandatory)][string]$LogFile,
        [int]$LineCount = 5
    )

    if (-not (Test-Path -LiteralPath $LogFile)) {
        Write-Info "ℹ️" "Log file not found yet: $LogFile"
        return
    }

    Write-Info "🗂" "Tail of preprocess log ($LogFile):"
    $tailLines = Get-Content -Path $LogFile -Tail $LineCount -Encoding utf8 |
        Where-Object { $_.Trim() -ne '' }

    Write-NonEmptyLines -Lines $tailLines
}

# ------------------------------------------------------------
# Environment and path configuration
# ------------------------------------------------------------
Set-Utf8Console
$env:ANONYMIZED_TELEMETRY = 'FALSE'

# Resolve paths relative to this script so the wrapper stays portable inside the repo.
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$CondaExe = "$env:USERPROFILE\anaconda3\Scripts\conda.exe"
$PyEnv = 'ai-env'

# Make `import core...` work consistently for the desktop-side modules.
$env:PYTHONPATH = Join-Path $RepoRoot 'desktop'

$LogsDir = Join-Path $RepoRoot 'logs'
$DataDir = Join-Path $RepoRoot 'data'
$BookmarksPath = Join-Path $DataDir 'Bookmarks'
$LoaderModule = 'preprocessing.bookmark_loader'
$PrecompModule = 'preprocessing.precompute_embeddings'

Ensure-Directory -Path $LogsDir

$timestamp = if ($LogTimestamp) { $LogTimestamp } else { Get-Date -Format 'yyyyMMdd_HHmmss' }
$env:LOG_TIMESTAMP = $timestamp
$env:LOG_BASENAME = 'preprocess'

$logFile = Join-Path $LogsDir "preprocess_$timestamp.log"
$transcript = Join-Path $LogsDir "preprocess_transcript_${timestamp}.log"

$globalStart = Get-Date

# ------------------------------------------------------------
# Main pipeline
# ------------------------------------------------------------
try {
    Start-Transcript -Path $transcript -Append -Force | Out-Null

    Write-Info "✅" "Starting preprocessing... ts=$timestamp"
    Write-Info "📌" "BOOKMARKS_PATH=$BookmarksPath"
    Write-Info "🐍" "Python (loader): module $LoaderModule"
    Write-Info "🧠" "Python (precompute): module $PrecompModule"
    Write-Info "🗂" "Logs: $LogsDir"

    # Stage 1 copies the browser bookmarks file into the repo's data directory.
    Invoke-PipelineStage `
        -Name 'Stage bookmarks' `
        -ModuleName $LoaderModule `
        -CondaExe $CondaExe `
        -EnvironmentName $PyEnv `
        -LogBanner '1' `
        -LogToConsole '0'

    # Stage 2 delegates change detection, embedding generation, artifact emission, and upsert to Python.
    $precomputeArgs = @('--bookmarks-path', $BookmarksPath, '--emit-artifact')
    if ($Force) {
        $precomputeArgs += '--force'
        Write-Info "📁" 'Force option specified. Re-indexing will be forced.'
    }

    Invoke-PipelineStage `
        -Name 'Precompute embeddings' `
        -ModuleName $PrecompModule `
        -CondaExe $CondaExe `
        -EnvironmentName $PyEnv `
        -Arguments $precomputeArgs `
        -LogBanner '0' `
        -LogToConsole '0'

    Show-LogTail -LogFile $logFile -LineCount 5

    $total = (Get-Date) - $globalStart
    Write-Success "✅" "[OK] Preprocessing completed. ts=$timestamp (total $(Format-Elapsed $total))"
} catch {
    Write-ErrorMsg $_.Exception.Message
    exit 1
} finally {
    Stop-ActiveTranscript
}
