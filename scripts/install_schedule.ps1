<#
.SYNOPSIS
    투자 에이전트 Windows 작업 스케줄러 등록 스크립트

.DESCRIPTION
    AI 자율투자 실험 시스템을 Windows 작업 스케줄러에 정기 작업으로 등록합니다.
    단일 인스턴스 실행 보장, 로그 관리, 시작/중지 기능을 제공합니다.

.PARAMETER TaskName
    작업 스케줄러에 표시될 작업 이름 (기본값: "InvestAgent-RunOnce")

.PARAMETER PythonPath
    Python 실행 파일 경로 (기본값: 현재 환경의 python.exe)

.PARAMETER ProjectPath
    프로젝트 루트 경로 (기본값: 스크립트 위치의 상위 폴더)

.PARAMETER DbPath
    SQLite DB 파일 경로 (기본값: data/agent.db)

.PARAMETER SettingsPath
    설정 파일 경로 (선택, 기본값: config/settings.local.yaml)

.PARAMETER AssetFilter
    처리할 자산 필터, 쉼표 구분 (예: "KRX:005930,US:VOO")

.PARAMETER IntervalMinutes
    실행 간격 (분, 기본값: 60)

.PARAMETER StartTime
    시작 시각 HH:MM (기본값: 09:00)

.PARAMETER Action
    수행할 작업: Install, Uninstall, Status, RunOnce (기본값: Install)

.EXAMPLE
    .\scripts\install_schedule.ps1 -TaskName "MyInvestAgent" -IntervalMinutes 60

.EXAMPLE
    .\scripts\install_schedule.ps1 -Action Uninstall

.EXAMPLE
    .\scripts\install_schedule.ps1 -Action Status

.EXAMPLE
    .\scripts\install_schedule.ps1 -Action RunOnce -AssetFilter "KRX:005930"
#>

param(
    [string]$TaskName = "InvestAgent-RunOnce",
    [string]$PythonPath = (Get-Command python).Source,
    [string]$ProjectPath = (Split-Path -Parent $PSScriptRoot),
    [string]$DbPath = "data/agent.db",
    [string]$SettingsPath = "config/settings.local.yaml",
    [string]$AssetFilter = "",
    [int]$IntervalMinutes = 60,
    [string]$StartTime = "09:00",
    [ValidateSet("Install", "Uninstall", "Status", "RunOnce")]
    [string]$Action = "Install"
)

# UTF-8 인코딩 설정
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 경로 정규화
$ProjectPath = Resolve-Path $ProjectPath
$DbFullPath = Join-Path $ProjectPath $DbPath
$SettingsFullPath = Join-Path $ProjectPath $SettingsPath
$RunnerScript = Join-Path $ProjectPath "scripts\run_scheduled.py"

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Host "[$timestamp] [$Level] $Message"
}

function Test-Prerequisites {
    Write-Log "사전 조건 확인 중..."

    # Python 확인
    if (-not (Test-Path $PythonPath)) {
        Write-Log "Python을 찾을 수 없습니다: $PythonPath" "ERROR"
        return $false
    }
    Write-Log "Python: $PythonPath"

    # 프로젝트 경로 확인
    if (-not (Test-Path $ProjectPath)) {
        Write-Log "프로젝트 경로가 없습니다: $ProjectPath" "ERROR"
        return $false
    }
    Write-Log "프로젝트: $ProjectPath"

    # DB 경로 확인 (디렉토리만 체크)
    $dbDir = Split-Path -Parent $DbFullPath
    if (-not (Test-Path $dbDir)) {
        Write-Log "DB 디렉토리 생성: $dbDir"
        New-Item -ItemType Directory -Path $dbDir -Force | Out-Null
    }

    # 설정 파일 확인
    if (-not (Test-Path $SettingsFullPath)) {
        Write-Log "설정 파일이 없습니다 (기본값 사용): $SettingsFullPath" "WARN"
    }

    # 러너 스크립트 확인/생성
    if (-not (Test-Path $RunnerScript)) {
        Write-Log "러너 스크립트 생성: $RunnerScript"
        Create-RunnerScript
    }

    return $true
}

function Create-RunnerScript {
    $scriptContent = @'
#!/usr/bin/env python3
"""스케줄러 전용 실행 진입점.

Windows 작업 스케줄러에서 호출용.
환경변수로 설정 전달:
- INVEST_DB_PATH: DB 경로 (필수)
- INVEST_SETTINGS_PATH: 설정 파일 경로 (선택)
- INVEST_ASSET_FILTER: 자산 필터 쉼표구분 (선택)
"""

import asyncio
import os
import sys

# 프로젝트 루트를 경로에 추가
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from invest_agent.runtime.scheduler import run_scheduled_task


async def main():
    db_path = os.environ.get("INVEST_DB_PATH", "data/agent.db")
    settings_path = os.environ.get("INVEST_SETTINGS_PATH")
    asset_filter = os.environ.get("INVEST_ASSET_FILTER")

    asset_list = None
    if asset_filter:
        asset_list = [a.strip().upper() for a in asset_filter.split(",") if a.strip()]

    await run_scheduled_task(
        db_path=db_path,
        settings_path=settings_path,
        asset_filter=asset_list,
    )


if __name__ == "__main__":
    asyncio.run(main())
'@
    $scriptContent | Set-Content -Path $RunnerScript -Encoding UTF8
}

function Install-Task {
    Write-Log "작업 스케줄러 등록: $TaskName"

    # 인수 구성
    $args = @(
        "run", "once",
        "--db", $DbFullPath,
        "--force"
    )
    if (Test-Path $SettingsFullPath) {
        $args += "--config", $SettingsFullPath
    }
    if ($AssetFilter) {
        $args += "--asset-filter", $AssetFilter
    }
    $argsStr = $args -join " "

    # 작업 실행 명령 (환경변수 포함)
    $envVars = @()
    $envVars += "INVEST_DB_PATH=`"$DbFullPath`""
    if (Test-Path $SettingsFullPath) {
        $envVars += "INVEST_SETTINGS_PATH=`"$SettingsFullPath`""
    }
    if ($AssetFilter) {
        $envVars += "INVEST_ASSET_FILTER=`"$AssetFilter`""
    }
    $envStr = $envVars -join " "

    $command = "$envStr $PythonPath `"$RunnerScript`" $argsStr"

    # schtasks 명령 구성
    $schtasksArgs = @(
        "/Create",
        "/TN", $TaskName,
        "/TR", $command,
        "/SC", "MINUTE",
        "/MO", $IntervalMinutes.ToString(),
        "/ST", $StartTime,
        "/F",           # 기존 작업 덮어쓰기
        "/RL", "HIGHEST", # 최고 권한
        "/IT"           # 사용자 로그온 시에만 실행 (대화형)
    )

    Write-Log "실행 명령: schtasks $($schtasksArgs -join ' ')"
    $result = schtasks @schtasksArgs 2>&1

    if ($LASTEXITCODE -eq 0) {
        Write-Log "작업 등록 성공!"
        Write-Log "작업 이름: $TaskName"
        Write-Log "실행 간격: ${IntervalMinutes}분"
        Write-Log "시작 시각: $StartTime"
        return $true
    } else {
        Write-Log "작업 등록 실패: $result" "ERROR"
        return $false
    }
}

function Uninstall-Task {
    Write-Log "작업 스케줄러 제거: $TaskName"
    $result = schtasks /Delete /TN $TaskName /F 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Log "작업 제거 성공"
        return $true
    } else {
        Write-Log "작업 제거 실패 (존재하지 않을 수 있음): $result" "WARN"
        return $false
    }
}

function Get-TaskStatus {
    Write-Log "작업 상태 조회: $TaskName"
    $result = schtasks /Query /TN $TaskName /V /FO CSV 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Log "작업 정보:"
        Write-Host $result
        return $true
    } else {
        Write-Log "작업을 찾을 수 없음: $result" "WARN"
        return $false
    }
}

function Run-Once {
    Write-Log "즉시 실행: $TaskName"
    $env:INVEST_DB_PATH = $DbFullPath
    if (Test-Path $SettingsFullPath) {
        $env:INVEST_SETTINGS_PATH = $SettingsFullPath
    }
    if ($AssetFilter) {
        $env:INVEST_ASSET_FILTER = $AssetFilter
    }

    $args = @("run", "once", "--db", $DbFullPath, "--force")
    if (Test-Path $SettingsFullPath) {
        $args += "--config", $SettingsFullPath
    }
    if ($AssetFilter) {
        $args += "--asset-filter", $AssetFilter
    }

    & $PythonPath @args
    return $LASTEXITCODE -eq 0
}

# 메인 실행
Write-Log "=== 투자 에이전트 스케줄러 관리 ==="
Write-Log "작업: $Action"
Write-Log "작업명: $TaskName"

if (-not (Test-Prerequisites)) {
    exit 1
}

switch ($Action) {
    "Install" { exit (if (Install-Task) { 0 } else { 1 }) }
    "Uninstall" { exit (if (Uninstall-Task) { 0 } else { 1 }) }
    "Status" { exit (if (Get-TaskStatus) { 0 } else { 1 }) }
    "RunOnce" { exit (if (Run-Once) { 0 } else { 1 }) }
}