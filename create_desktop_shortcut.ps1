# Cria um atalho no Ambiente de Trabalho para destruição imediata com 1 clique

$wshShell = New-Object -ComObject WScript.Shell
$desktop = [System.Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "Nuke Shorts Sandbox.lnk"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$targetScript = Join-Path $scriptDir "nuke.ps1"

$shortcut = $wshShell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = "powershell.exe"
$shortcut.Arguments = "-ExecutionPolicy Bypass -NoExit -File `"$targetScript`""
$shortcut.WorkingDirectory = $scriptDir
$shortcut.Description = "Elimina 100% do ambiente shorts-sandbox"
$shortcut.IconLocation = "shell32.dll,238" # Ícone de aviso / paragem
$shortcut.Save()

Write-Host "[OK] Atalho criado no Ambiente de Trabalho: $shortcutPath" -ForegroundColor Green
