# Nexus Defender - Microsoft Defender control panel
# Uses the Microsoft Defender already installed in Windows. It is not a separate AV engine.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Wait-ForKey {
    Write-Host ""
    Read-Host "Нажми Enter, чтобы продолжить"
}
function Get-DefenderCommand {
    $cmd = Get-Command Get-MpComputerStatus -ErrorAction SilentlyContinue
    if (-not $cmd) {
        Write-Host "Microsoft Defender cmdlets не найдены. Проверь, что Microsoft Defender доступен в этой версии Windows." -ForegroundColor Red
        return $false
    }
    return $true
}
function Show-Status {
    try {
        $s = Get-MpComputerStatus
        Write-Host ""
        Write-Host "Состояние Microsoft Defender" -ForegroundColor Cyan
        [pscustomobject]@{
            "Антивирус включён" = $s.AntivirusEnabled
            "Защита в реальном времени" = $s.RealTimeProtectionEnabled
            "Защита от шпионского ПО" = $s.AntispywareEnabled
            "Поведение" = $s.BehaviorMonitorEnabled
            "Сетевой экран" = "Проверяется отдельно в Безопасности Windows"
            "Версия базы" = $s.AntivirusSignatureVersion
            "Обновление базы" = $s.AntivirusSignatureLastUpdated
        } | Format-List
    } catch {
        Write-Host "Не удалось прочитать статус: $($_.Exception.Message)" -ForegroundColor Red
    }
}
function Update-Signatures {
    try {
        Update-MpSignature
        Write-Host "Запрос обновления баз Defender отправлен." -ForegroundColor Green
    } catch {
        Write-Host "Не удалось обновить базы. Возможно, нужны права администратора: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
function Start-Scan([string]$Kind) {
    try {
        Start-MpScan -ScanType $Kind
        Write-Host "Команда проверки ($Kind) отправлена Microsoft Defender." -ForegroundColor Green
    } catch {
        Write-Host "Не удалось запустить проверку: $($_.Exception.Message)" -ForegroundColor Red
    }
}

if (-not (Get-DefenderCommand)) { Wait-ForKey; exit 1 }
while ($true) {
    Clear-Host
    Write-Host "NEXUS DEFENDER" -ForegroundColor Cyan
    Write-Host "Microsoft Defender для Windows"
    Write-Host "--------------------------------"
    Write-Host "1. Состояние защиты"
    Write-Host "2. Обновить базы"
    Write-Host "3. Быстрая проверка"
    Write-Host "4. Полная проверка"
    Write-Host "5. Выборочная проверка папки"
    Write-Host "6. Открыть Безопасность Windows"
    Write-Host "0. Выход"
    $choice = Read-Host "Выбери действие"
    switch ($choice) {
        "1" { Show-Status; Wait-ForKey }
        "2" { Update-Signatures; Wait-ForKey }
        "3" { Start-Scan "QuickScan"; Wait-ForKey }
        "4" { Start-Scan "FullScan"; Wait-ForKey }
        "5" {
            $folder = Read-Host "Введи полный путь к папке для проверки"
            if (Test-Path -LiteralPath $folder -PathType Container) {
                try {
                    Start-MpScan -ScanType CustomScan -ScanPath $folder
                    Write-Host "Выборочная проверка запущена." -ForegroundColor Green
                } catch {
                    Write-Host "Ошибка: $($_.Exception.Message)" -ForegroundColor Red
                }
            } else { Write-Host "Папка не найдена." -ForegroundColor Yellow }
            Wait-ForKey
        }
        "6" { Start-Process "windowsdefender:" }
        "0" { break }
        default { Write-Host "Неизвестный пункт."; Start-Sleep -Seconds 1 }
    }
    if ($choice -eq "0") { break }
}
