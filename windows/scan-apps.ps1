<#
.SYNOPSIS
    Scans installed Windows applications, portable apps, VS Code extensions,
    and pip/npm globals, mapping them to Arch Linux equivalents.

.DESCRIPTION
    Reads app_catalog.json, inventories Registry Uninstall entries as well as
    portable app folders across AppData and extra drives, classifies each app
    (convert_and_install, replace_with_linux, wine_or_proton, incompatible_drop,
    or unclassified_review), and writes apps-manifest.json for migrate_apps.py.

    Optionally supports -UninstallWindowsOnly (with confirmation) to remove
    Windows-only apps that cannot be migrated directly to Linux.

.EXAMPLE
    .\scan-apps.ps1
    Print a summary of all installed apps and write apps-manifest.json in the current directory.

.EXAMPLE
    .\scan-apps.ps1 -OutputDir "F:\WinToLinBackup"
    Write apps-manifest.json and package lists into an existing export bundle.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = "High")]
param(
    [Parameter(Mandatory = $false)]
    [string]$OutputDir = ".",

    [Parameter(Mandatory = $false)]
    [string]$CatalogPath = "",

    [Parameter(Mandatory = $false)]
    [string]$UserProfileOverride = "",

    [Parameter(Mandatory = $false)]
    [string]$MockAppsPath = "",

    [switch]$UninstallWindowsOnly,
    [switch]$SkipDevToolLists
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($CatalogPath)) {
    $CatalogPath = Join-Path (Split-Path -Parent $PSScriptRoot) "app_catalog.json"
}
if (-not (Test-Path -LiteralPath $CatalogPath)) {
    throw "App catalog not found: $CatalogPath"
}

$catalog = Get-Content -LiteralPath $CatalogPath -Raw -Encoding UTF8 | ConvertFrom-Json
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$discoveredRaw = New-Object System.Collections.ArrayList

if (-not [string]::IsNullOrWhiteSpace($MockAppsPath) -and (Test-Path -LiteralPath $MockAppsPath)) {
    $parsedMock = Get-Content -LiteralPath $MockAppsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $mockItems = if ($parsedMock -is [System.Array]) { $parsedMock } else { @($parsedMock) }
    foreach ($m in $mockItems) {
        [void]$discoveredRaw.Add([PSCustomObject]@{
            name             = [string]$m.name
            version          = [string]$m.version
            install_location = [string]$m.install_location
            uninstall_string = [string]$m.uninstall_string
            source           = "mock"
        })
    }
} else {
    $uninstallPaths = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    $regApps = @(Get-ItemProperty $uninstallPaths -ErrorAction SilentlyContinue | Where-Object {
        $_.PSObject.Properties.Match("DisplayName").Count -gt 0 -and
        -not [string]::IsNullOrWhiteSpace($_.DisplayName) -and
        -not ($_.PSObject.Properties.Match("SystemComponent").Count -gt 0 -and $_.SystemComponent -eq 1)
    })

    $seenNames = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($app in $regApps) {
        $dName = ([string]$app.DisplayName).Trim()
        if (-not $seenNames.Add($dName)) { continue }
        $ver = ""
        if ($app.PSObject.Properties.Match("DisplayVersion").Count -gt 0 -and $app.DisplayVersion) { $ver = [string]$app.DisplayVersion }
        $loc = ""
        if ($app.PSObject.Properties.Match("InstallLocation").Count -gt 0 -and $app.InstallLocation) { $loc = [string]$app.InstallLocation }
        $uninst = ""
        if ($app.PSObject.Properties.Match("QuietUninstallString").Count -gt 0 -and $app.QuietUninstallString) {
            $uninst = [string]$app.QuietUninstallString
        } elseif ($app.PSObject.Properties.Match("UninstallString").Count -gt 0 -and $app.UninstallString) {
            $uninst = [string]$app.UninstallString
        }

        [void]$discoveredRaw.Add([PSCustomObject]@{
            name             = $dName
            version          = $ver
            install_location = $loc
            uninstall_string = $uninst
            source           = "registry"
        })
    }

    # Probe portable / AppData / multi-drive apps not in Uninstall registry
    $probeHints = @(
        @{ Name = "Blender"; Path = (Join-Path $env:APPDATA "Blender Foundation\Blender") },
        @{ Name = "Kdenlive"; Path = (Join-Path $env:APPDATA "kdenlive") },
        @{ Name = "Visual Studio Code"; Path = (Join-Path $env:APPDATA "Code") },
        @{ Name = "Discord"; Path = (Join-Path $env:APPDATA "discord") },
        @{ Name = "Spotify"; Path = (Join-Path $env:LOCALAPPDATA "Spotify") },
        @{ Name = "Telegram Desktop"; Path = (Join-Path $env:APPDATA "Telegram Desktop") },
        @{ Name = "Stremio"; Path = (Join-Path $env:APPDATA "stremio") },
        @{ Name = "Opera"; Path = (Join-Path $env:APPDATA "Opera Software") },
        @{ Name = "Google Chrome"; Path = (Join-Path $env:LOCALAPPDATA "Google\Chrome") },
        @{ Name = "OBS Studio"; Path = (Join-Path $env:APPDATA "obs-studio") },
        @{ Name = "qBittorrent"; Path = (Join-Path $env:APPDATA "qBittorrent") },
        @{ Name = "Paint.NET"; Path = (Join-Path $env:LOCALAPPDATA "Paint.NET") },
        @{ Name = "Rufus"; Path = (Join-Path $env:LOCALAPPDATA "Rufus") },
        @{ Name = "GitHub Desktop"; Path = (Join-Path $env:LOCALAPPDATA "GitHubDesktop") },
        @{ Name = "Epic Games Launcher"; Path = (Join-Path $env:LOCALAPPDATA "EpicGamesLauncher") },
        @{ Name = "GOG Galaxy"; Path = (Join-Path $env:LOCALAPPDATA "GOG.com") },
        @{ Name = "Cloudflare WARP"; Path = (Join-Path $env:APPDATA "com.cloudflare") },
        @{ Name = "LibreSprite"; Path = (Join-Path $env:APPDATA "LibreSprite") },
        @{ Name = "Tiled"; Path = (Join-Path $env:APPDATA "Tiled") },
        @{ Name = "PCSX2"; Path = (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "PCSX2") },
        @{ Name = "VALORANT"; Path = (Join-Path $env:LOCALAPPDATA "VALORANT") }
    )

    if (-not [string]::IsNullOrWhiteSpace($UserProfileOverride)) {
        $probeHints = @()
    }

    foreach ($hint in $probeHints) {
        if (-not (Test-Path -LiteralPath $hint.Path -ErrorAction SilentlyContinue)) { continue }
        if ($seenNames.Contains($hint.Name)) { continue }
        [void]$seenNames.Add($hint.Name)
        [void]$discoveredRaw.Add([PSCustomObject]@{
            name             = $hint.Name
            version          = ""
            install_location = $hint.Path
            uninstall_string = ""
            source           = "portable_or_appdata"
        })
    }

    # Check fixed drives for VirtualBox / Vagrant / portable folders if not already seen
    if ([string]::IsNullOrWhiteSpace($UserProfileOverride)) {
        $fixedDrives = @([System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [System.IO.DriveType]::Fixed -and $_.IsReady })
        foreach ($drv in $fixedDrives) {
            foreach ($pair in @(
                @{ Folder = "VirtualBox"; Name = "Oracle VirtualBox" },
                @{ Folder = "Vagrant"; Name = "Vagrant" }
            )) {
                $cand = Join-Path $drv.Name $pair.Folder
                if ((Test-Path -LiteralPath $cand -ErrorAction SilentlyContinue) -and -not $seenNames.Contains($pair.Name)) {
                    [void]$seenNames.Add($pair.Name)
                    [void]$discoveredRaw.Add([PSCustomObject]@{
                        name             = $pair.Name
                        version          = ""
                        install_location = $cand
                        uninstall_string = ""
                        source           = "drive_folder"
                    })
                }
            }
        }
    }
}

# Classify each discovered app
$classified = New-Object System.Collections.ArrayList
$matchedRuleIds = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)

foreach ($app in $discoveredRaw) {
    $matchedRule = $null
    foreach ($rule in $catalog.rules) {
        if ($app.name -match $rule.match_regex) {
            $matchedRule = $rule
            break
        }
    }

    if ($matchedRule) {
        if (-not $matchedRuleIds.Add($matchedRule.id) -and $matchedRule.id -ne "windows_redist" -and $matchedRule.id -ne "nvidia_windows") {
            # Avoid duplicate entries for the same logical app (e.g. registry + AppData hint)
            continue
        }
        [void]$classified.Add([PSCustomObject]@{
            id               = $matchedRule.id
            windows_name     = $app.name
            version          = $app.version
            install_location = $app.install_location
            uninstall_string = $app.uninstall_string
            source           = $app.source
            strategy         = $matchedRule.strategy
            arch_pacman      = @($matchedRule.arch_pacman)
            arch_aur         = @($matchedRule.arch_aur)
            arch_flatpak     = $matchedRule.arch_flatpak
            notes            = $matchedRule.notes
        })
    } elseif ($app.install_location -and ($app.install_location -match '(?i)\\(SteamLibrary|Games|Cracked Games)\\')) {
        [void]$classified.Add([PSCustomObject]@{
            id               = ("game_" + ($app.name -replace '[^a-zA-Z0-9._-]', '_'))
            windows_name     = $app.name
            version          = $app.version
            install_location = $app.install_location
            uninstall_string = $app.uninstall_string
            source           = $app.source
            strategy         = "wine_or_proton"
            arch_pacman      = @()
            arch_aur         = @()
            arch_flatpak     = $null
            notes            = "Windows game; run on Arch via Steam Proton or Lutris/Bottles (saves preserved)."
        })
    } else {
        [void]$classified.Add([PSCustomObject]@{
            id               = ("unclassified_" + ($app.name -replace '[^a-zA-Z0-9._-]', '_'))
            windows_name     = $app.name
            version          = $app.version
            install_location = $app.install_location
            uninstall_string = $app.uninstall_string
            source           = $app.source
            strategy         = "unclassified_review"
            arch_pacman      = @()
            arch_aur         = @()
            arch_flatpak     = $null
            notes            = "Review manually: check pacman/AUR or run via Wine/Bottles if needed."
        })
    }
}

$outFull = [System.IO.Path]::GetFullPath($OutputDir)
New-Item -ItemType Directory -Path $outFull -Force | Out-Null

# Capture VS Code extensions, pip packages, npm globals
$devLists = [PSCustomObject]@{
    vscode_extensions = $false
    pip_requirements  = $false
    npm_globals       = $false
}

if (-not $SkipDevToolLists -and [string]::IsNullOrWhiteSpace($MockAppsPath)) {
    if (Get-Command code -ErrorAction SilentlyContinue) {
        try {
            $exts = @(& code --list-extensions 2>$null)
            if ($exts.Count -gt 0) {
                [System.IO.File]::WriteAllText((Join-Path $outFull "vscode-extensions.txt"), ($exts -join "`n") + "`n", $utf8NoBom)
                $devLists.vscode_extensions = $true
            }
        } catch {}
    }
    if (Get-Command pip -ErrorAction SilentlyContinue) {
        try {
            $pipOut = @(& pip list --format=freeze 2>$null)
            if ($pipOut.Count -gt 0) {
                [System.IO.File]::WriteAllText((Join-Path $outFull "pip-requirements.txt"), ($pipOut -join "`n") + "`n", $utf8NoBom)
                $devLists.pip_requirements = $true
            }
        } catch {}
    }
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        try {
            $npmJson = (& npm list -g --depth=0 --json 2>$null) | ConvertFrom-Json
            if ($npmJson -and $npmJson.dependencies) {
                $pkgNames = @($npmJson.dependencies.PSObject.Properties.Name | Where-Object { $_ -ne "npm" -and $_ -ne "corepack" })
                if ($pkgNames.Count -gt 0) {
                    [System.IO.File]::WriteAllText((Join-Path $outFull "npm-globals.txt"), ($pkgNames -join "`n") + "`n", $utf8NoBom)
                    $devLists.npm_globals = $true
                }
            }
        } catch {}
    }
}

$manifestObj = [PSCustomObject]@{
    schema_version = 1
    created_utc    = [DateTime]::UtcNow.ToString("o")
    total_apps     = $classified.Count
    dev_lists      = $devLists
    apps           = @($classified)
}

$appsManifestPath = Join-Path $outFull "apps-manifest.json"
[System.IO.File]::WriteAllText($appsManifestPath, ($manifestObj | ConvertTo-Json -Depth 8), $utf8NoBom)
Copy-Item -LiteralPath $CatalogPath -Destination (Join-Path $outFull "app_catalog.json") -Force

$linuxDir = Join-Path (Split-Path -Parent $PSScriptRoot) "linux"
foreach ($scriptName in @("migrate-apps.sh", "migrate_apps.py", "install-game-drivers.sh", "install_game_drivers.py")) {
    $srcScript = Join-Path $linuxDir $scriptName
    if (Test-Path -LiteralPath $srcScript) {
        Copy-Item -LiteralPath $srcScript -Destination (Join-Path $outFull $scriptName) -Force
    }
}

Write-Host ""
Write-Host "=== WinToLin App Migration Plan ($($classified.Count) detected) ===" -ForegroundColor Cyan
foreach ($group in ($classified | Group-Object strategy)) {
    Write-Host ("  [{0}] ({1})" -f $group.Name, $group.Count) -ForegroundColor Yellow
    foreach ($item in $group.Group) {
        $pkgs = @($item.arch_pacman + $item.arch_aur)
        if ($item.arch_flatpak) { $pkgs += "flatpak:$($item.arch_flatpak)" }
        $pkgStr = if ($pkgs.Count -gt 0) { $pkgs -join ", " } else { "-" }
        Write-Host ("    - {0,-38} -> {1}" -f $item.windows_name, $pkgStr)
    }
}
Write-Host ("Apps manifest written to: {0}" -f $appsManifestPath) -ForegroundColor Green

# Optional Windows-only uninstaller (strictly opt-in)
if ($UninstallWindowsOnly) {
    $removable = @($classified | Where-Object {
        ($_.strategy -in @("replace_with_linux", "incompatible_drop")) -and
        -not [string]::IsNullOrWhiteSpace($_.uninstall_string)
    })
    Write-Host ""
    Write-Host "Windows-only apps queued for removal: $($removable.Count)" -ForegroundColor Magenta
    foreach ($rem in $removable) {
        if ($PSCmdlet.ShouldProcess($rem.windows_name, "Uninstall Windows app ($($rem.uninstall_string))")) {
            Write-Host "  Uninstalling $($rem.windows_name)..."
            Start-Process -FilePath "cmd.exe" -ArgumentList "/c", $rem.uninstall_string -Wait -NoNewWindow
        }
    }
}
