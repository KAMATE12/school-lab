$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $project

# RU: Добавляем раскрытие использования ИИ, не заменяя существующий файл.
# EN: Append the AI disclosure without replacing the existing document.
$aiPath = Join-Path $project "AI_USAGE.md"
$aiText = [IO.File]::ReadAllText($aiPath)
$aiHeading = "## Использование ИИ в лабораторной работе 4"
if (-not $aiText.Contains($aiHeading)) {
    $aiAppend = @'

## Использование ИИ в лабораторной работе 4

ChatGPT помог спроектировать и объяснить ограниченные повторы, диагностику, историю попыток, SQLite-восстановление, решение преподавателя, чтение отчёта студентом, контрактные тесты плагинов и документацию. Студент запускает команды, проверяет итоговую версию и должен уметь объяснить код. Проверка независимым студентом или преподавателем отмечается только после фактического запуска в чистом окружении.
'@
    [IO.File]::AppendAllText($aiPath, $aiAppend, [Text.UTF8Encoding]::new($false))
}

# RU: Добавляем ссылку на инструкцию, сохраняя остальную часть README.
# EN: Add a link to the runbook while preserving the rest of README.
$readmePath = Join-Path $project "README.md"
$readmeText = [IO.File]::ReadAllText($readmePath)
$readmeLink = "LAB4_RUNBOOK_FR.md"
if (-not $readmeText.Contains($readmeLink)) {
    $readmeAppend = "`r`n`r`n## Лабораторная работа 4`r`n`r`nИнструкция по повторам, восстановлению, SQLite, решениям преподавателя и проверке релиза: [LAB4_RUNBOOK_FR.md](LAB4_RUNBOOK_FR.md).`r`n"
    [IO.File]::AppendAllText($readmePath, $readmeAppend, [Text.UTF8Encoding]::new($false))
}

Write-Host "AI_USAGE.md and README.md updated without replacing their existing contents."
