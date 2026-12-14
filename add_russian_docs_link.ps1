$ErrorActionPreference = "Stop"
$readmePath = Join-Path $PSScriptRoot "README.md"
$readmeText = [IO.File]::ReadAllText($readmePath)

if (-not $readmeText.Contains("README_RU.md")) {
    $append = "`r`n`r`n## Russian documentation`r`n`r`nSee [README_RU.md](README_RU.md) for the Russian-language project documentation.`r`n"
    [IO.File]::AppendAllText($readmePath, $append, [Text.UTF8Encoding]::new($false))
}

Write-Host "README.md now links to README_RU.md."
