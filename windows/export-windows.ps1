<#
.SYNOPSIS
    Exports Windows user directories, dotfiles, game saves (including Documents
    and Public Documents), multi-drive user data, and installed app migration
    manifests into a self-contained Arch Linux bundle.

.DESCRIPTION
    1. Discovers dotfiles & app configs (SSH, GPG, Git, VS Code, OBS, Blender,
       Kdenlive, qBittorrent, Firefox, PCSX2, etc.).
    2. Discovers game saves across known_games, Saved Games, Documents\My Games,
       AppData\LocalLow, Public\Documents, and heuristically inside Documents.
    3. Collects XDG user directories (Desktop, Documents, Downloads, Music,
       Pictures, Videos) excluding any claimed game saves/configs so nothing
       is duplicated.
    4. Scans all fixed drives (C:, D:, E:, ...) for user data folders, Steam
       libraries, and embedded save folders inside standalone game directories,
       producing a full drives-inventory.json report so no data is missed.
    5. Optionally runs scan-apps.ps1 to export apps-manifest.json and Arch
       Linux package/config migration scripts into the bundle.

.EXAMPLE
    .\export-windows.ps1 -ScanOnly
    Preview everything across all drives without copying files.

.EXAMPLE
    .\export-windows.ps1 -Destination "F:\WinToLinBackup"
    Perform a full zero-data-loss export to F:\WinToLinBackup.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$Destination,

    [Parameter(Mandatory = $false)]
    [string]$MappingsPath = "",

    [switch]$ScanOnly,
    [switch]$DryRun,
    [switch]$SkipPersonal,
    [switch]$SkipDotfiles,
    [switch]$SkipGames,
    [switch]$SkipSteamUserdata,
    [switch]$SkipExtraDrives,
    [switch]$KeepOtherDrives,
    [switch]$CDriveOnly,
    [switch]$IncludeAllDrives,
    [switch]$SkipApps,
    [switch]$IncludeGameBinaries,
    [switch]$HashAll,
    [switch]$NoHash,

    [string[]]$CustomSavePaths = @(),
    [string]$UserProfileOverride = "",
    [string[]]$ExtraDriveRoots = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($MappingsPath)) {
    $MappingsPath = Join-Path (Split-Path -Parent $PSScriptRoot) "mappings.json"
}

if (-not $ScanOnly -and [string]::IsNullOrWhiteSpace($Destination)) {
    throw "Please specify -Destination <path> (or use -ScanOnly to inspect without exporting)."
}

if (-not (Test-Path -LiteralPath $MappingsPath)) {
    throw "Mappings file not found: $MappingsPath"
}

$mappings = Get-Content -LiteralPath $MappingsPath -Raw -Encoding UTF8 | ConvertFrom-Json

function Normalize-PathKey {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return "" }
    return ([System.IO.Path]::GetFullPath($Path)).TrimEnd('\', '/').ToLowerInvariant()
}

function Format-ByteSize {
    param([long]$Bytes)
    if ($Bytes -ge 1GB) { return ("{0:N2} GB" -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ("{0:N2} MB" -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ("{0:N2} KB" -f ($Bytes / 1KB)) }
    return "$Bytes B"
}

function Get-KnownFolderMap {
    param([string]$ProfileOverride)

    if (-not [string]::IsNullOrWhiteSpace($ProfileOverride)) {
        $base = [System.IO.Path]::GetFullPath($ProfileOverride)
        return @{
            USERPROFILE         = $base
            LOCAL_DOCUMENTS     = (Join-Path $base "Documents")
            PUBLIC              = (Join-Path $base "Public")
            Desktop             = (Join-Path $base "Desktop")
            MyDocuments         = (Join-Path $base "Documents")
            Downloads           = (Join-Path $base "Downloads")
            MyMusic             = (Join-Path $base "Music")
            MyPictures          = (Join-Path $base "Pictures")
            MyVideos            = (Join-Path $base "Videos")
            APPDATA             = (Join-Path $base "AppData\Roaming")
            LOCALAPPDATA        = (Join-Path $base "AppData\Local")
            LOCALLOW            = (Join-Path $base "AppData\LocalLow")
            SAVEDGAMES          = (Join-Path $base "Saved Games")
            "PROGRAMFILES(X86)" = (Join-Path $base "Program Files (x86)")
            PROGRAMFILES        = (Join-Path $base "Program Files")
        }
    }

    $shellFoldersKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    $shellProps = $null
    if (Test-Path -LiteralPath $shellFoldersKey) {
        $shellProps = Get-ItemProperty -LiteralPath $shellFoldersKey -ErrorAction SilentlyContinue
    }

    $savedGames = Join-Path $env:USERPROFILE "Saved Games"
    if ($shellProps -and $shellProps.PSObject.Properties.Match("{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}").Count -gt 0) {
        $rawSaved = $shellProps."{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"
        if (-not [string]::IsNullOrWhiteSpace($rawSaved)) {
            $savedGames = [Environment]::ExpandEnvironmentVariables($rawSaved)
        }
    }

    $downloads = Join-Path $env:USERPROFILE "Downloads"
    if ($shellProps -and $shellProps.PSObject.Properties.Match("{374DE290-123F-4565-9164-39C4925E467B}").Count -gt 0) {
        $rawDl = $shellProps."{374DE290-123F-4565-9164-39C4925E467B}"
        if (-not [string]::IsNullOrWhiteSpace($rawDl)) {
            $downloads = [Environment]::ExpandEnvironmentVariables($rawDl)
        }
    }

    $docs = [Environment]::GetFolderPath("MyDocuments")
    if ([string]::IsNullOrWhiteSpace($docs)) { $docs = Join-Path $env:USERPROFILE "Documents" }

    $desktop = [Environment]::GetFolderPath("Desktop")
    if ([string]::IsNullOrWhiteSpace($desktop)) { $desktop = Join-Path $env:USERPROFILE "Desktop" }

    $music = [Environment]::GetFolderPath("MyMusic")
    if ([string]::IsNullOrWhiteSpace($music)) { $music = Join-Path $env:USERPROFILE "Music" }

    $pictures = [Environment]::GetFolderPath("MyPictures")
    if ([string]::IsNullOrWhiteSpace($pictures)) { $pictures = Join-Path $env:USERPROFILE "Pictures" }

    $videos = [Environment]::GetFolderPath("MyVideos")
    if ([string]::IsNullOrWhiteSpace($videos)) { $videos = Join-Path $env:USERPROFILE "Videos" }

    $localAppData = $env:LOCALAPPDATA
    $localLow = Join-Path $env:USERPROFILE "AppData\LocalLow"
    if (-not [string]::IsNullOrWhiteSpace($localAppData)) {
        $localLow = Join-Path (Split-Path -Parent $localAppData) "LocalLow"
    }

    $publicDir = $env:PUBLIC
    if ([string]::IsNullOrWhiteSpace($publicDir)) { $publicDir = "C:\Users\Public" }

    return @{
        USERPROFILE         = $env:USERPROFILE
        LOCAL_DOCUMENTS     = (Join-Path $env:USERPROFILE "Documents")
        PUBLIC              = $publicDir
        Desktop             = $desktop
        MyDocuments         = $docs
        Downloads           = $downloads
        MyMusic             = $music
        MyPictures          = $pictures
        MyVideos            = $videos
        APPDATA             = $env:APPDATA
        LOCALAPPDATA        = $localAppData
        LOCALLOW            = $localLow
        SAVEDGAMES          = $savedGames
        "PROGRAMFILES(X86)" = ${env:ProgramFiles(x86)}
        PROGRAMFILES        = $env:ProgramFiles
    }
}

$folderMap = Get-KnownFolderMap -ProfileOverride $UserProfileOverride

function Expand-WindowsTemplate {
    param([string]$Template)
    if ([string]::IsNullOrWhiteSpace($Template)) { return "" }

    $result = $Template
    $tokenMap = @{
        "%USERPROFILE%"       = $folderMap.USERPROFILE
        "%PUBLIC%"            = $folderMap.PUBLIC
        "%APPDATA%"           = $folderMap.APPDATA
        "%LOCALAPPDATA%"      = $folderMap.LOCALAPPDATA
        "%LOCALLOW%"          = $folderMap.LOCALLOW
        "%DOCUMENTS%"         = $folderMap.MyDocuments
        "%SAVEDGAMES%"        = $folderMap.SAVEDGAMES
        "%PROGRAMFILES(X86)%" = $folderMap."PROGRAMFILES(X86)"
        "%PROGRAMFILES%"      = $folderMap.PROGRAMFILES
    }

    foreach ($key in $tokenMap.Keys) {
        $val = $tokenMap[$key]
        if (-not [string]::IsNullOrWhiteSpace($val)) {
            $result = [regex]::Replace(
                $result,
                [regex]::Escape($key),
                { param($m) $val },
                [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
            )
        }
    }

    return [Environment]::ExpandEnvironmentVariables($result)
}

function Is-PathUnderAny {
    param(
        [string]$CandidateNorm,
        [System.Collections.Generic.HashSet[string]]$ClaimedSet
    )
    if (-not $ClaimedSet -or $ClaimedSet.Count -eq 0) { return $false }
    if ($ClaimedSet.Contains($CandidateNorm)) { return $true }
    foreach ($claimed in $ClaimedSet) {
        if ($CandidateNorm.StartsWith($claimed + "\") -or $CandidateNorm.StartsWith($claimed + "/")) {
            return $true
        }
    }
    return $false
}

function Collect-EntryFiles {
    param(
        [string]$SourcePath,
        [string[]]$ExcludeDirs,
        [System.Collections.Generic.HashSet[string]]$ClaimedSet
    )

    $files = New-Object System.Collections.ArrayList
    if (-not (Test-Path -LiteralPath $SourcePath -ErrorAction SilentlyContinue)) { return ,$files }

    $excludeSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($d in $ExcludeDirs) {
        if (-not [string]::IsNullOrWhiteSpace($d)) { [void]$excludeSet.Add($d) }
    }

    $item = Get-Item -LiteralPath $SourcePath -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return ,$files }
    if (-not $item.PSIsContainer) {
        if ($item.Name -in @("desktop.ini", "Thumbs.db")) { return ,$files }
        [void]$files.Add([PSCustomObject]@{
            FullPath     = $item.FullName
            RelativePath = $item.Name
            Length       = [long]$item.Length
            LastWriteUtc = $item.LastWriteTimeUtc.ToString("o")
        })
        return ,$files
    }

    $rootFull = [System.IO.Path]::GetFullPath($item.FullName).TrimEnd('\', '/')
    $stack = New-Object System.Collections.Generic.Stack[string]
    $stack.Push($rootFull)

    while ($stack.Count -gt 0) {
        $currentDir = $stack.Pop()
        $currentNorm = Normalize-PathKey $currentDir
        if ($ClaimedSet -and ($currentNorm -ne (Normalize-PathKey $rootFull)) -and (Is-PathUnderAny -CandidateNorm $currentNorm -ClaimedSet $ClaimedSet)) {
            continue
        }

        # A partial directory walk must not be mistaken for a complete backup.
        $children = @(Get-ChildItem -LiteralPath $currentDir -Force -ErrorAction Stop)
        foreach ($child in $children) {
            if ($child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                continue
            }
            if ($child.PSIsContainer) {
                $relDir = $child.FullName.Substring($rootFull.Length).TrimStart('\', '/')
                if ($excludeSet.Contains($child.Name) -or $excludeSet.Contains($relDir)) {
                    continue
                }
                $childNorm = Normalize-PathKey $child.FullName
                if ($ClaimedSet -and (Is-PathUnderAny -CandidateNorm $childNorm -ClaimedSet $ClaimedSet)) {
                    continue
                }
                $stack.Push($child.FullName)
            } else {
                if ($child.Name -in @("desktop.ini", "Thumbs.db")) { continue }
                $rel = $child.FullName.Substring($rootFull.Length).TrimStart('\', '/') -replace '\\', '/'
                [void]$files.Add([PSCustomObject]@{
                    FullPath     = $child.FullName
                    RelativePath = $rel
                    Length       = [long]$child.Length
                    LastWriteUtc = $child.LastWriteTimeUtc.ToString("o")
                })
            }
        }
    }

    return ,$files
}

function Test-FolderLooksLikeGameSave {
    param(
        [System.IO.DirectoryInfo]$Folder,
        [object]$Heuristics
    )

    $knownNames = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($n in $Heuristics.known_folder_names) { [void]$knownNames.Add($n) }
    if ($knownNames.Contains($Folder.Name)) { return $true }

    $extSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($ext in $Heuristics.save_file_extensions) { [void]$extSet.Add($ext) }

    $kwSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($kw in $Heuristics.save_subfolder_keywords) { [void]$kwSet.Add($kw) }

    $subDirs = @(Get-ChildItem -LiteralPath $Folder.FullName -Directory -ErrorAction Stop)
    foreach ($sd in $subDirs) {
        if ($kwSet.Contains($sd.Name)) { return $true }
    }

    # Shallow check (depth <= 2) for save file extensions
    $queue = New-Object System.Collections.Generic.Queue[object]
    $queue.Enqueue(@{ Path = $Folder.FullName; Depth = 0 })
    while ($queue.Count -gt 0) {
        $node = $queue.Dequeue()
        $items = @(Get-ChildItem -LiteralPath $node.Path -Force -ErrorAction Stop)
        foreach ($it in $items) {
            if ($it.PSIsContainer) {
                if ($node.Depth -lt 2) {
                    $queue.Enqueue(@{ Path = $it.FullName; Depth = ($node.Depth + 1) })
                }
            } else {
                if ($extSet.Contains($it.Extension)) {
                    return $true
                }
            }
        }
    }

    return $false
}

function Get-SteamLibraryManifest {
    param([string]$SteamLibPath)
    $steamApps = Join-Path $SteamLibPath "steamapps"
    $games = New-Object System.Collections.ArrayList
    if (-not (Test-Path -LiteralPath $steamApps)) { return ,$games }

    $acfs = @(Get-ChildItem -LiteralPath $steamApps -Filter "appmanifest_*.acf" -File -ErrorAction Stop)
    foreach ($acf in $acfs) {
        $raw = Get-Content -LiteralPath $acf.FullName -Raw -ErrorAction SilentlyContinue
        $appid = ""
        $name = ""
        if ($raw -match '"appid"\s+"(\d+)"') { $appid = $Matches[1] }
        if ($raw -match '"name"\s+"([^"]+)"') { $name = $Matches[1] }
        if ($appid) {
            [void]$games.Add([PSCustomObject]@{
                appid  = $appid
                name   = $name
                source = $SteamLibPath
            })
        }
    }
    return $games.ToArray()
}

function Resolve-DriveLinuxTarget {
    param(
        [string]$DriveTag,
        [string]$FolderName
    )
    $lower = $FolderName.ToLowerInvariant()
    if ($lower -in @("photos", "pictures", "wallpapers")) {
        return "`$XDG_PICTURES_DIR/From_${DriveTag}_$FolderName"
    }
    if ($lower -in @("videos", "recordings")) {
        return "`$XDG_VIDEOS_DIR/From_${DriveTag}_$FolderName"
    }
    if ($lower -in @("music", "audio")) {
        return "`$XDG_MUSIC_DIR/From_${DriveTag}_$FolderName"
    }
    if ($lower -in @("projects", "github", "hackathons", "pygame", "sfml", "learning")) {
        return "`$HOME/Projects/${DriveTag}_$FolderName"
    }
    return "`$HOME/MigratedDrives/$DriveTag/$FolderName"
}

# Build export plan
$exportEntries = New-Object System.Collections.ArrayList
$claimedSaveOrConfigPaths = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)

# Exclude the destination directory itself if it sits inside a scanned tree
if (-not [string]::IsNullOrWhiteSpace($Destination)) {
    [void]$claimedSaveOrConfigPaths.Add((Normalize-PathKey $Destination))
}

# 1. Dotfiles and App Configs (collect first so e.g. Documents\PCSX2 is claimed cleanly)
if (-not $SkipDotfiles) {
    foreach ($df in $mappings.dotfiles_and_configs) {
        $srcPath = Expand-WindowsTemplate -Template $df.windows_path
        if ([string]::IsNullOrWhiteSpace($srcPath) -or -not (Test-Path -LiteralPath $srcPath -ErrorAction SilentlyContinue)) {
            continue
        }
        $exclude = @()
        if ($df.PSObject.Properties.Match("exclude_dirs").Count -gt 0 -and $df.exclude_dirs) {
            $exclude = @($df.exclude_dirs)
        }
        $item = Get-Item -LiteralPath $srcPath -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) { continue }
        $files = Collect-EntryFiles -SourcePath $srcPath -ExcludeDirs $exclude -ClaimedSet $null
        if ($files.Count -gt 0) {
            [void]$claimedSaveOrConfigPaths.Add((Normalize-PathKey $srcPath))
            [void]$exportEntries.Add([PSCustomObject]@{
                id                 = "dotfile_$($df.id)"
                kind               = "dotfile"
                name               = $df.id
                windows_source     = $srcPath
                bundle_rel_root    = "payload/dotfiles/$($df.id)"
                is_single_file     = (-not $item.PSIsContainer)
                xdg_env            = $null
                linux_rel_home     = $null
                linux_target       = $df.linux_target
                permissions        = $df.permissions
                steam_appid        = $null
                proton_rel_user    = $null
                linux_native_path  = $null
                hash_files         = (-not $NoHash.IsPresent)
                files              = $files
            })
        }
    }
}

# 2. Game Saves (Known games -> Auto save roots -> Documents heuristics -> Steam userdata -> Custom)
if (-not $SkipGames) {
    foreach ($game in $mappings.known_games) {
        $srcPath = Expand-WindowsTemplate -Template $game.windows_path
        if ([string]::IsNullOrWhiteSpace($srcPath) -or -not (Test-Path -LiteralPath $srcPath -ErrorAction SilentlyContinue)) {
            continue
        }
        $item = Get-Item -LiteralPath $srcPath -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) { continue }
        $files = Collect-EntryFiles -SourcePath $srcPath -ExcludeDirs @() -ClaimedSet $null
        if ($files.Count -gt 0) {
            [void]$claimedSaveOrConfigPaths.Add((Normalize-PathKey $srcPath))
            [void]$exportEntries.Add([PSCustomObject]@{
                id                 = "game_$($game.id)"
                kind               = "known_game"
                name               = $game.name
                game_id            = $game.id
                windows_source     = $srcPath
                bundle_rel_root    = "payload/games/known/$($game.id)"
                is_single_file     = (-not $item.PSIsContainer)
                xdg_env            = $null
                linux_rel_home     = $null
                linux_target       = "`$XDG_DATA_HOME/game-saves/known/$($game.id)"
                permissions        = "default"
                steam_appid        = $game.steam_appid
                proton_rel_user    = $game.proton_rel_user
                linux_native_path  = $game.linux_native_path
                hash_files         = (-not $NoHash.IsPresent)
                files              = $files
            })
        }
    }

    foreach ($root in $mappings.auto_save_roots) {
        $rootPath = Expand-WindowsTemplate -Template $root.windows_path
        if ([string]::IsNullOrWhiteSpace($rootPath) -or -not (Test-Path -LiteralPath $rootPath -ErrorAction SilentlyContinue)) {
            continue
        }
        $exclude = @()
        if ($root.exclude_dirs) { $exclude = @($root.exclude_dirs) }
        $excludeSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
        foreach ($e in $exclude) { [void]$excludeSet.Add($e) }

        $includeOnlySet = $null
        if ($root.PSObject.Properties.Match("include_only_dirs").Count -gt 0 -and $root.include_only_dirs) {
            $includeOnlySet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
            foreach ($inc in $root.include_only_dirs) { [void]$includeOnlySet.Add($inc) }
        }

        $topItems = @(Get-ChildItem -LiteralPath $rootPath -Force -ErrorAction Stop)
        foreach ($top in $topItems) {
            if ($top.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }
            if ($includeOnlySet -and (-not $top.PSIsContainer -or -not $includeOnlySet.Contains($top.Name))) { continue }
            if ($top.PSIsContainer -and $excludeSet.Contains($top.Name)) { continue }

            $topNorm = Normalize-PathKey $top.FullName
            if (Is-PathUnderAny -CandidateNorm $topNorm -ClaimedSet $claimedSaveOrConfigPaths) {
                continue
            }

            $files = Collect-EntryFiles -SourcePath $top.FullName -ExcludeDirs $exclude -ClaimedSet $claimedSaveOrConfigPaths
            if ($files.Count -gt 0) {
                [void]$claimedSaveOrConfigPaths.Add($topNorm)
                $safeName = $top.Name -replace '[^a-zA-Z0-9._-]', '_'
                $protonRel = "$($root.proton_rel_user)/$($top.Name)"
                [void]$exportEntries.Add([PSCustomObject]@{
                    id                 = "auto_$($root.id)_$safeName"
                    kind               = "auto_save"
                    name               = $top.Name
                    category           = $root.category
                    windows_source     = $top.FullName
                    bundle_rel_root    = "payload/games/auto/$($root.category)/$($top.Name)"
                    is_single_file     = (-not $top.PSIsContainer)
                    xdg_env            = $null
                    linux_rel_home     = $null
                    linux_target       = "`$XDG_DATA_HOME/game-saves/$($root.category)/$($top.Name)"
                    permissions        = "default"
                    steam_appid        = $null
                    proton_rel_user    = $protonRel
                    linux_native_path  = $null
                    hash_files         = (-not $NoHash.IsPresent)
                    files              = $files
                })
            }
        }
    }

    # Documents Game Save Heuristic Scanner (captures games stored directly inside Documents)
    if ($mappings.PSObject.Properties.Match("documents_save_heuristics").Count -gt 0) {
        $heuristics = $mappings.documents_save_heuristics
        $nonGameSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
        foreach ($ng in $heuristics.non_game_exclude_names) { [void]$nonGameSet.Add($ng) }

        $docRoots = New-Object System.Collections.Generic.List[string]
        if (-not [string]::IsNullOrWhiteSpace($folderMap.MyDocuments) -and (Test-Path -LiteralPath $folderMap.MyDocuments -ErrorAction SilentlyContinue)) {
            [void]$docRoots.Add($folderMap.MyDocuments)
        }
        if (-not [string]::IsNullOrWhiteSpace($folderMap.LOCAL_DOCUMENTS) -and (Test-Path -LiteralPath $folderMap.LOCAL_DOCUMENTS -ErrorAction SilentlyContinue)) {
            if ((Normalize-PathKey $folderMap.LOCAL_DOCUMENTS) -ne (Normalize-PathKey $folderMap.MyDocuments)) {
                [void]$docRoots.Add($folderMap.LOCAL_DOCUMENTS)
            }
        }

        foreach ($docRoot in $docRoots) {
            $docDirs = @(Get-ChildItem -LiteralPath $docRoot -Directory -Force -ErrorAction Stop)
            foreach ($dir in $docDirs) {
                if ($dir.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }
                if ($nonGameSet.Contains($dir.Name)) { continue }

                $dirNorm = Normalize-PathKey $dir.FullName
                if (Is-PathUnderAny -CandidateNorm $dirNorm -ClaimedSet $claimedSaveOrConfigPaths) {
                    continue
                }

                if (Test-FolderLooksLikeGameSave -Folder $dir -Heuristics $heuristics) {
                    $files = Collect-EntryFiles -SourcePath $dir.FullName -ExcludeDirs @() -ClaimedSet $claimedSaveOrConfigPaths
                    if ($files.Count -gt 0) {
                        [void]$claimedSaveOrConfigPaths.Add($dirNorm)
                        $safeName = $dir.Name -replace '[^a-zA-Z0-9._-]', '_'
                        [void]$exportEntries.Add([PSCustomObject]@{
                            id                 = "docs_save_$safeName"
                            kind               = "auto_save"
                            name               = $dir.Name
                            category           = "documents"
                            windows_source     = $dir.FullName
                            bundle_rel_root    = "payload/games/auto/documents/$($dir.Name)"
                            is_single_file     = $false
                            xdg_env            = $null
                            linux_rel_home     = $null
                            linux_target       = "`$XDG_DATA_HOME/game-saves/documents/$($dir.Name)"
                            permissions        = "default"
                            steam_appid        = $null
                            proton_rel_user    = "Documents/$($dir.Name)"
                            linux_native_path  = $null
                            hash_files         = (-not $NoHash.IsPresent)
                            files              = $files
                        })
                    }
                }
            }
        }
    }

    if (-not $SkipSteamUserdata) {
        foreach ($cand in $mappings.steam.windows_userdata_candidates) {
            $steamPath = Expand-WindowsTemplate -Template $cand
            if ([string]::IsNullOrWhiteSpace($steamPath) -or -not (Test-Path -LiteralPath $steamPath -ErrorAction SilentlyContinue)) {
                continue
            }
            $files = Collect-EntryFiles -SourcePath $steamPath -ExcludeDirs @() -ClaimedSet $null
            if ($files.Count -gt 0) {
                [void]$exportEntries.Add([PSCustomObject]@{
                    id                 = "steam_userdata"
                    kind               = "steam_userdata"
                    name               = "Steam userdata"
                    windows_source     = $steamPath
                    bundle_rel_root    = "payload/steam_userdata"
                    is_single_file     = $false
                    xdg_env            = $null
                    linux_rel_home     = $null
                    linux_target       = $mappings.steam.linux_userdata_target
                    permissions        = "default"
                    steam_appid        = $null
                    proton_rel_user    = $null
                    linux_native_path  = $null
                    hash_files         = (-not $NoHash.IsPresent)
                    files              = $files
                })
                break
            }
        }
    }

    # Custom save paths passed via -CustomSavePaths
    $customIndex = 0
    foreach ($customRaw in $CustomSavePaths) {
        $customPath = Expand-WindowsTemplate -Template $customRaw
        if ([string]::IsNullOrWhiteSpace($customPath) -or -not (Test-Path -LiteralPath $customPath -ErrorAction SilentlyContinue)) {
            Write-Warning "Custom save path not found, skipping: $customRaw"
            continue
        }
        $customIndex++
        $item = Get-Item -LiteralPath $customPath -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) { continue }
        $files = Collect-EntryFiles -SourcePath $customPath -ExcludeDirs @() -ClaimedSet $null
        if ($files.Count -gt 0) {
            [void]$claimedSaveOrConfigPaths.Add((Normalize-PathKey $customPath))
            $baseName = $item.Name
            $safeName = $baseName -replace '[^a-zA-Z0-9._-]', '_'
            [void]$exportEntries.Add([PSCustomObject]@{
                id                 = "custom_${customIndex}_$safeName"
                kind               = "custom_save"
                name               = $baseName
                windows_source     = $customPath
                bundle_rel_root    = "payload/games/custom/${customIndex}_$baseName"
                is_single_file     = (-not $item.PSIsContainer)
                xdg_env            = $null
                linux_rel_home     = $null
                linux_target       = "`$XDG_DATA_HOME/game-saves/custom/${customIndex}_$baseName"
                permissions        = "default"
                steam_appid        = $null
                proton_rel_user    = $null
                linux_native_path  = $null
                hash_files         = (-not $NoHash.IsPresent)
                files              = $files
            })
        }
    }
}

# 3. XDG User Directories (runs AFTER game saves & dotfiles so claimed saves in Documents are excluded!)
if (-not $SkipPersonal) {
    foreach ($xdg in $mappings.xdg_user_dirs) {
        $srcPath = $folderMap[$xdg.windows_known_folder]
        if ([string]::IsNullOrWhiteSpace($srcPath) -or -not (Test-Path -LiteralPath $srcPath -ErrorAction SilentlyContinue)) {
            continue
        }
        $exclude = @()
        if ($xdg.exclude_dirs) { $exclude = @($xdg.exclude_dirs) }

        $files = Collect-EntryFiles -SourcePath $srcPath -ExcludeDirs $exclude -ClaimedSet $claimedSaveOrConfigPaths
        if ($files.Count -gt 0) {
            [void]$exportEntries.Add([PSCustomObject]@{
                id                 = "xdg_$($xdg.id)"
                kind               = "xdg_dir"
                name               = $xdg.linux_rel_home
                windows_source     = $srcPath
                bundle_rel_root    = "payload/xdg/$($xdg.id)"
                is_single_file     = $false
                xdg_env            = $xdg.xdg_env
                linux_rel_home     = $xdg.linux_rel_home
                linux_target       = "`$HOME/$($xdg.linux_rel_home)"
                permissions        = "default"
                steam_appid        = $null
                proton_rel_user    = $null
                linux_native_path  = $null
                hash_files         = ($HashAll.IsPresent -and -not $NoHash.IsPresent)
                files              = $files
            })
        }
    }
}

# 4. Multi-Drive Scan & Preservation (C:\ custom folders, D:\, E:\, etc.)
$driveInventory = New-Object System.Collections.ArrayList
$discoveredSteamGames = New-Object System.Collections.ArrayList

$keepOtherDrivesEffective = $KeepOtherDrives.IsPresent -or $CDriveOnly.IsPresent
if (-not $keepOtherDrivesEffective -and -not $IncludeAllDrives.IsPresent -and -not $SkipExtraDrives.IsPresent -and $ExtraDriveRoots.Count -eq 0 -and -not [string]::IsNullOrWhiteSpace($Destination)) {
    $destRoot = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Destination))
    if ($destRoot -and ($destRoot.ToUpperInvariant() -ne "C:\")) {
        $destDriveObj = @([System.IO.DriveInfo]::GetDrives() | Where-Object { $_.Name.Equals($destRoot, [StringComparison]::OrdinalIgnoreCase) })
        if ($destDriveObj.Count -gt 0 -and $destDriveObj[0].DriveType -eq [System.IO.DriveType]::Fixed) {
            $keepOtherDrivesEffective = $true
            Write-Host "Destination is on internal drive $destRoot; enabling -KeepOtherDrives automatically (keeping D:/E: files in place while backing up C:)." -ForegroundColor Cyan
        }
    }
}

if (-not $SkipExtraDrives) {
    $driveScanCfg = $mappings.drive_scan
    $sysSkipSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($s in $driveScanCfg.system_skip_dirs) { [void]$sysSkipSet.Add($s) }

    $winAppDirSet = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($w in $driveScanCfg.windows_app_dirs) { [void]$winAppDirSet.Add($w) }

    $steamLibNames = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($sl in $driveScanCfg.steam_library_dir_names) { [void]$steamLibNames.Add($sl) }

    $gameDirNames = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    foreach ($gd in $driveScanCfg.game_dir_names) { [void]$gameDirNames.Add($gd) }

    $rootsToScan = New-Object System.Collections.Generic.List[object]
    if ($ExtraDriveRoots.Count -gt 0) {
        $idx = 0
        foreach ($er in $ExtraDriveRoots) {
            if (Test-Path -LiteralPath $er) {
                $idx++
                $leaf = Split-Path -Leaf $er
                $tag = ($leaf -replace '[^a-zA-Z0-9]', '')
                if ([string]::IsNullOrWhiteSpace($tag)) { $tag = "Drive$idx" }
                [void]$rootsToScan.Add([PSCustomObject]@{ RootPath = $er; DriveTag = $tag })
            }
        }
    } else {
        $fixedDrives = @([System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [System.IO.DriveType]::Fixed -and $_.IsReady })
        foreach ($drv in $fixedDrives) {
            $tag = $drv.Name.Substring(0, 1).ToUpperInvariant()
            [void]$rootsToScan.Add([PSCustomObject]@{ RootPath = $drv.Name; DriveTag = $tag })
        }
    }

    foreach ($drvInfo in $rootsToScan) {
        $rootItems = @(Get-ChildItem -LiteralPath $drvInfo.RootPath -Force -ErrorAction Stop)
        foreach ($item in $rootItems) {
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }

            $itemNorm = Normalize-PathKey $item.FullName
            if (Is-PathUnderAny -CandidateNorm $itemNorm -ClaimedSet $claimedSaveOrConfigPaths) {
                continue
            }

            if ($item.PSIsContainer) {
                if ($sysSkipSet.Contains($item.Name)) {
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "system_skipped"
                    })
                    continue
                }

                # Steam library?
                $hasSteamApps = Test-Path -LiteralPath (Join-Path $item.FullName "steamapps") -ErrorAction SilentlyContinue
                if ($steamLibNames.Contains($item.Name) -or $hasSteamApps) {
                    $steamAppsFound = @(Get-SteamLibraryManifest -SteamLibPath $item.FullName)
                    foreach ($sg in $steamAppsFound) { [void]$discoveredSteamGames.Add($sg) }
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "steam_library"; app_count = $steamAppsFound.Count
                    })
                    if (-not $IncludeGameBinaries) { continue }
                }

                # Windows installed app folder on D:\ / E:\ (handled by app migrator)
                if ($winAppDirSet.Contains($item.Name)) {
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "windows_app_replaced_on_arch"
                    })
                    continue
                }

                # Standalone game folder (scan for any local save directories inside, skip huge binaries unless -IncludeGameBinaries)
                if ($gameDirNames.Contains($item.Name)) {
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "standalone_games_dir"
                    })
                    if (-not $IncludeGameBinaries) {
                        # Still scan inside for portable save folders (Save, Saves, SaveData, steam_settings, Profile)
                        $saveSubKeywords = @("Save", "Saves", "SaveData", "Saved", "Profile", "Profiles", "steam_settings")
                        $gameSubs = @(Get-ChildItem -LiteralPath $item.FullName -Directory -ErrorAction Stop)
                        foreach ($gs in $gameSubs) {
                            $candidateSaveDirs = @(Get-ChildItem -LiteralPath $gs.FullName -Directory -Recurse -Depth 2 -ErrorAction Stop | Where-Object { $saveSubKeywords -contains $_.Name })
                            foreach ($csd in $candidateSaveDirs) {
                                $csdFiles = Collect-EntryFiles -SourcePath $csd.FullName -ExcludeDirs @() -ClaimedSet $claimedSaveOrConfigPaths
                                if ($csdFiles.Count -gt 0) {
                                    [void]$claimedSaveOrConfigPaths.Add((Normalize-PathKey $csd.FullName))
                                    $safeGame = ($gs.Name + "_" + $csd.Name) -replace '[^a-zA-Z0-9._-]', '_'
                                    [void]$exportEntries.Add([PSCustomObject]@{
                                        id                 = "drive_gamesave_$($drvInfo.DriveTag)_$safeGame"
                                        kind               = "auto_save"
                                        name               = "$($gs.Name) ($($csd.Name))"
                                        category           = "portable_game_dirs"
                                        windows_source     = $csd.FullName
                                        bundle_rel_root    = "payload/games/auto/portable_game_dirs/$($gs.Name)/$($csd.Name)"
                                        is_single_file     = $false
                                        xdg_env            = $null
                                        linux_rel_home     = $null
                                        linux_target       = "`$XDG_DATA_HOME/game-saves/portable_game_dirs/$($gs.Name)/$($csd.Name)"
                                        permissions        = "default"
                                        steam_appid        = $null
                                        proton_rel_user    = $null
                                        linux_native_path  = $null
                                        hash_files         = (-not $NoHash.IsPresent)
                                        files              = $csdFiles
                                    })
                                }
                            }
                        }
                        continue
                    }
                }

                # User data folder on drive -> preserve if copying all drives, or record in inventory if KeepOtherDrives
                if ($keepOtherDrivesEffective -and ($drvInfo.DriveTag -ne "C")) {
                    $linuxDest = Resolve-DriveLinuxTarget -DriveTag $drvInfo.DriveTag -FolderName $item.Name
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "kept_in_place_on_drive"; linux_target = $linuxDest
                    })
                    continue
                }
                $files = Collect-EntryFiles -SourcePath $item.FullName -ExcludeDirs @() -ClaimedSet $claimedSaveOrConfigPaths
                if ($files.Count -gt 0) {
                    $safeFolder = $item.Name -replace '[^a-zA-Z0-9._-]', '_'
                    $linuxDest = Resolve-DriveLinuxTarget -DriveTag $drvInfo.DriveTag -FolderName $item.Name
                    [void]$driveInventory.Add([PSCustomObject]@{
                        drive = $drvInfo.DriveTag; name = $item.Name; path = $item.FullName; classification = "user_data_exported"; linux_target = $linuxDest
                    })
                    [void]$exportEntries.Add([PSCustomObject]@{
                        id                 = "drive_$($drvInfo.DriveTag)_$safeFolder"
                        kind               = "drive_data"
                        name               = "$($drvInfo.DriveTag):\$($item.Name)"
                        windows_source     = $item.FullName
                        bundle_rel_root    = "payload/drives/$($drvInfo.DriveTag)/$($item.Name)"
                        is_single_file     = $false
                        xdg_env            = $null
                        linux_rel_home     = $null
                        linux_target       = $linuxDest
                        permissions        = "default"
                        steam_appid        = $null
                        proton_rel_user    = $null
                        linux_native_path  = $null
                        hash_files         = ($HashAll.IsPresent -and -not $NoHash.IsPresent)
                        files              = $files
                    })
                }
            } else {
                # Root-level loose files (skip system pagefile/hiberfil)
                if ($sysSkipSet.Contains($item.Name)) { continue }
                if ($keepOtherDrivesEffective -and ($drvInfo.DriveTag -ne "C")) { continue }
                $safeFile = $item.Name -replace '[^a-zA-Z0-9._-]', '_'
                $singleList = New-Object System.Collections.ArrayList
                [void]$singleList.Add([PSCustomObject]@{
                    FullPath     = $item.FullName
                    RelativePath = $item.Name
                    Length       = [long]$item.Length
                    LastWriteUtc = $item.LastWriteTimeUtc.ToString("o")
                })
                [void]$exportEntries.Add([PSCustomObject]@{
                    id                 = "drivefile_$($drvInfo.DriveTag)_$safeFile"
                    kind               = "drive_data"
                    name               = "$($drvInfo.DriveTag):\$($item.Name)"
                    windows_source     = $item.FullName
                    bundle_rel_root    = "payload/drives/$($drvInfo.DriveTag)/_root_files/$safeFile"
                    is_single_file     = $true
                    xdg_env            = $null
                    linux_rel_home     = $null
                    linux_target       = "`$HOME/MigratedDrives/$($drvInfo.DriveTag)/$($item.Name)"
                    permissions        = "default"
                    steam_appid        = $null
                    proton_rel_user    = $null
                    linux_native_path  = $null
                    hash_files         = (-not $NoHash.IsPresent)
                    files              = $singleList
                })
            }
        }
    }
}

# Print summary
Write-Host ""
Write-Host "=== WinToLin Export Plan ===" -ForegroundColor Cyan
$grandFiles = 0
[long]$grandBytes = 0

foreach ($entry in $exportEntries) {
    $count = $entry.files.Count
    [long]$bytes = 0
    foreach ($f in $entry.files) { $bytes += $f.Length }
    $grandFiles += $count
    $grandBytes += $bytes

    $targetDesc = $entry.linux_target
    if ($entry.steam_appid) {
        $targetDesc = "$targetDesc (Steam AppID: $($entry.steam_appid))"
    }
    Write-Host ("  [{0,-12}] {1,-36} {2,6} files ({3,10}) -> {4}" -f $entry.kind, $entry.name, $count, (Format-ByteSize $bytes), $targetDesc)
}

if ($driveInventory.Count -gt 0) {
    Write-Host ""
    Write-Host "=== Multi-Drive Classification ===" -ForegroundColor Cyan
    foreach ($di in $driveInventory) {
        Write-Host ("  [{0}:] {1,-34} -> {2}" -f $di.drive, $di.name, $di.classification)
    }
}

Write-Host ""
Write-Host ("Total: {0} groups, {1} files, {2}" -f $exportEntries.Count, $grandFiles, (Format-ByteSize $grandBytes)) -ForegroundColor Green

if ($ScanOnly) {
    Write-Host "ScanOnly complete. No files were copied." -ForegroundColor Yellow
    exit 0
}

$destFull = [System.IO.Path]::GetFullPath($Destination)
if ($DryRun) {
    Write-Host "DryRun complete. Would export bundle to: $destFull" -ForegroundColor Yellow
    exit 0
}

# Execute actual copy
New-Item -ItemType Directory -Path $destFull -Force | Out-Null

# A previous successful manifest must not make a failed refresh look complete.
$oldManifest = Join-Path $destFull "manifest.json"
if (Test-Path -LiteralPath $oldManifest) {
    Remove-Item -LiteralPath $oldManifest -Force
}

$manifestEntries = New-Object System.Collections.ArrayList

foreach ($entry in $exportEntries) {
    $entryBundleDir = Join-Path $destFull ($entry.bundle_rel_root -replace '/', '\')
    New-Item -ItemType Directory -Path $entryBundleDir -Force | Out-Null

    $manifestFiles = New-Object System.Collections.ArrayList
    foreach ($f in $entry.files) {
        $destFile = Join-Path $entryBundleDir ($f.RelativePath -replace '/', '\')
        $destParent = Split-Path -Parent $destFile
        if (-not (Test-Path -LiteralPath $destParent)) {
            New-Item -ItemType Directory -Path $destParent -Force | Out-Null
        }

        Copy-Item -LiteralPath $f.FullPath -Destination $destFile -Force -ErrorAction Stop
        if (-not (Test-Path -LiteralPath $destFile -PathType Leaf) -or (Get-Item -LiteralPath $destFile).Length -ne $f.Length) {
            throw "Export verification failed for '$($f.FullPath)' -> '$destFile'"
        }

        $sha256 = $null
        if ($entry.hash_files) {
            $sha256 = (Get-FileHash -LiteralPath $f.FullPath -Algorithm SHA256).Hash.ToLowerInvariant()
        }

        [void]$manifestFiles.Add([PSCustomObject]@{
            rel_path       = $f.RelativePath
            size           = $f.Length
            mtime_utc      = $f.LastWriteUtc
            sha256         = $sha256
        })
    }

    [void]$manifestEntries.Add([PSCustomObject]@{
        id                = $entry.id
        kind              = $entry.kind
        name              = $entry.name
        windows_source    = $entry.windows_source
        bundle_rel_root   = $entry.bundle_rel_root
        is_single_file    = $entry.is_single_file
        xdg_env           = $entry.xdg_env
        linux_rel_home    = $entry.linux_rel_home
        linux_target      = $entry.linux_target
        permissions       = $entry.permissions
        steam_appid       = $entry.steam_appid
        proton_rel_user   = $entry.proton_rel_user
        linux_native_path = $entry.linux_native_path
        files             = @($manifestFiles)
    })
}

$manifestObj = [PSCustomObject]@{
    schema_version    = 1
    created_utc       = [DateTime]::UtcNow.ToString("o")
    source_os         = "Windows"
    source_computer   = $env:COMPUTERNAME
    source_user       = $env:USERNAME
    total_files       = $grandFiles
    total_bytes       = $grandBytes
    entries           = @($manifestEntries)
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $destFull "manifest.json"), ($manifestObj | ConvertTo-Json -Depth 10), $utf8NoBom)

$drivesObj = [PSCustomObject]@{
    schema_version         = 1
    created_utc            = [DateTime]::UtcNow.ToString("o")
    drive_items            = @($driveInventory)
    discovered_steam_games = @($discoveredSteamGames)
}
[System.IO.File]::WriteAllText((Join-Path $destFull "drives-inventory.json"), ($drivesObj | ConvertTo-Json -Depth 6), $utf8NoBom)

# Copy mappings.json and Arch restore scripts into the bundle
$repoRoot = Split-Path -Parent $PSScriptRoot
Copy-Item -LiteralPath $MappingsPath -Destination (Join-Path $destFull "mappings.json") -Force

$linuxDir = Join-Path $repoRoot "linux"
foreach ($scriptName in @("restore-arch.sh", "restore_arch.py", "migrate-apps.sh", "migrate_apps.py", "install-game-drivers.sh", "install_game_drivers.py", "launch-wintolin-arch.sh")) {
    $srcScript = Join-Path $linuxDir $scriptName
    if (Test-Path -LiteralPath $srcScript) {
        Copy-Item -LiteralPath $srcScript -Destination (Join-Path $destFull $scriptName) -Force
    }
}

$appDir = Join-Path $repoRoot "app"
foreach ($guiFile in @("wintolin_core.py", "wintolin_gui.py")) {
    $srcGui = Join-Path $appDir $guiFile
    if (Test-Path -LiteralPath $srcGui) {
        Copy-Item -LiteralPath $srcGui -Destination (Join-Path $destFull $guiFile) -Force
    }
}

# Run installed-app scanner to attach apps-manifest.json if available
if (-not $SkipApps) {
    $scanAppsScript = Join-Path $PSScriptRoot "scan-apps.ps1"
    if (Test-Path -LiteralPath $scanAppsScript) {
        & $scanAppsScript -OutputDir $destFull -UserProfileOverride $UserProfileOverride
    }
}

Write-Host ""
Write-Host "Export complete! Self-contained bundle written to: $destFull" -ForegroundColor Green
if ($keepOtherDrivesEffective) {
    Write-Host ""
    Write-Host "IMPORTANT before installing Arch Linux (since you are keeping D:/E: intact):" -ForegroundColor Yellow
    Write-Host "  1. Disable Windows Fast Startup before shutting down (run 'powercfg /h off' in Admin CMD or hold Shift+Restart)" -ForegroundColor Yellow
    Write-Host "     so D: and E: NTFS partitions mount cleanly in Arch Linux." -ForegroundColor Yellow
    Write-Host "  2. In the Arch installer, ONLY partition/format your C: (Windows) partition -- leave D: and E: untouched." -ForegroundColor Yellow
    Write-Host "  3. Once Arch boots, mount the backup drive (e.g. 'sudo mount -t ntfs3 /dev/<part> /mnt/backup') and run:" -ForegroundColor Cyan
} else {
    Write-Host "Next steps on Arch Linux (after mounting this drive and cd'ing into the bundle):" -ForegroundColor Cyan
}
Write-Host "  1. Restore files & game saves:  bash restore-arch.sh --apply" -ForegroundColor Cyan
Write-Host "  2. Install game/GPU drivers:    bash install-game-drivers.sh --apply" -ForegroundColor Cyan
Write-Host "  3. Migrate / install Linux apps: bash migrate-apps.sh --apply" -ForegroundColor Cyan
