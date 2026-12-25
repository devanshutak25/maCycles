# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

<#
.SYNOPSIS
Install or uninstall Cycles for Maya 2026 or 2027 (maCycles) for the current user. No administrator rights needed.

.DESCRIPTION
Run from the unzipped package (install.bat runs this). The package is for one Maya version, told by its usd-*
folder (usd-0.25.5: Maya 2026, usd-0.25.11: Maya 2027). It checks that Maya and MayaUSD, copies the package to
the install folder (default %LOCALAPPDATA%\maCycles, maCycles-2027 for Maya 2027), writes the Maya module file
(maCycles.mod or maCycles-2027.mod) into the user's Maya modules folder and adds "Maya <version> (Cycles)"
shortcuts (desktop and Start menu) that start Maya with the right USD and load the maCycles plug-in. Files it
replaces are kept as <file>.maCycles-backup and put back by -Uninstall. Maya's preferences (pluginPrefs.mel) are not changed: the shortcut loads the plug-ins.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File install.ps1
powershell -ExecutionPolicy Bypass -File install.ps1 -InstallDir D:\Tools\maCycles
powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
#>
param(
    # Install folder; asked for when not given (default %LOCALAPPDATA%\maCycles, maCycles-2027 for Maya 2027).
    [string]$InstallDir,
    # Maya folder; default from the registry, else C:\Program Files\Autodesk\Maya<version>.
    [string]$MayaDir,
    # Folder for the shortcuts instead of the desktop and Start menu (tests).
    [string]$ShortcutDir,
    # MayaUSD module file; default the one the MayaUSD installer registers (Common Files).
    [string]$MayaUsdMod,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

# The build links MayaUSD's own USD libraries: it needs this USD version and is made for this MayaUSD.
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'usd-0.25.11')) {
    $MayaVersion, $MayaUsdVersion, $UsdVersion = '2027', '0.38.0', '0.25.11'
    $DefaultName, $ModName, $ModFolder, $UsdArgs = 'maCycles-2027', 'maCycles-2027.mod', 'usd-0.25.11', ''
    $OtherUsd = 'usd-0.25.5'
} else {
    $MayaVersion, $MayaUsdVersion, $UsdVersion = '2026', '0.34.5', '0.25.5'
    $DefaultName, $ModName = 'maCycles', 'maCycles.mod'
    $OtherUsd = 'usd-0.25.11'
    # Maya 2026 has two USD versions: no module folder with its default one, 0.24.11.
    $ModFolder, $UsdArgs = 'usd-%MULTI_USD_VERSION%', '-usdVersion 0.25.5 '
}
$StateName = 'maCycles-install.json'
$MayaUsdUrl = 'https://github.com/Autodesk/maya-usd/releases'
$ShortcutName = "Maya $MayaVersion (Cycles).lnk"
# What Cycles asks for (device/cuda/device.cpp). With an older driver it renders on the CPU.
$MinDriver = [version]'580.0'

$NotPlain = '[^\x20-\x7E]'

function Say($text) { Write-Host $text }
function Fail($text) { Write-Host ''; Write-Host "ERROR: $text" -ForegroundColor Red; exit 1 }

function Get-MayaAppDir {
    # Maya's user folder: MAYA_APP_DIR if set, else Documents\maya.
    if ($env:MAYA_APP_DIR) { return $env:MAYA_APP_DIR }
    return Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'maya'
}

function Test-InUse($dir) {
    # A running Maya with Cycles loaded holds hdCycles.dll open.
    foreach ($dll in @(Get-ChildItem -LiteralPath $dir -Filter hdCycles.dll -Recurse -ErrorAction SilentlyContinue)) {
        try { [IO.File]::Open($dll.FullName, 'Open', 'ReadWrite', 'None').Close() } catch { return $true }
    }
    return $false
}

function Get-Owner($path) {
    # The install folder that a module file or shortcut of this installer belongs to, else $null.
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    # Shortcuts hold UTF-16 text; our paths are ASCII (see Invoke-Install).
    $text = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($path)) -replace "`0", ''
    if ($text -match '(?m)^\+ .* maCycles \S+ (.+)/usd-' -or $text -match '-log "([^"]+)\\maya_output\.txt"') {
        return $Matches[1] -replace '/', '\'
    }
    return $null
}

function Save-Original($path, $dir) {
    # Keep a file that is not from this installer, once. One of another maCycles folder now belongs to this
    # install: the uninstall of the other folder must leave it alone.
    if (-not (Test-Path -LiteralPath $path)) { return }
    $owner = Get-Owner $path
    if ($owner -and ($owner -eq $dir -or -not (Test-Path -LiteralPath $owner))) { return }
    $state = if ($owner) { Read-State $owner } else { $null }
    if ($state) {
        $state.files = @($state.files | Where-Object { $_ -ne $path })
        Write-State $owner $state
    } elseif (-not (Test-Path -LiteralPath "$path.maCycles-backup")) {
        Copy-Item -LiteralPath $path "$path.maCycles-backup"
        Say "  backup: $path.maCycles-backup"
    }
}

function Restore-Original($path, $dir) {
    $backup = "$path.maCycles-backup"
    # maCycles 0.1.0 could back up its own files: do not restore one whose folder is gone.
    $owner = Get-Owner $backup
    if ($owner -and ($owner -eq $dir -or -not (Test-Path -LiteralPath $owner))) { Remove-Item -LiteralPath $backup }
    if (Test-Path -LiteralPath $backup) {
        Move-Item -Force -LiteralPath $backup $path
        Say "  restored: $path"
    } elseif (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path
        Say "  removed: $path"
    }
}

function Read-State($dir) {
    $file = Join-Path $dir $StateName
    if (Test-Path -LiteralPath $file) { return Get-Content -Raw -Encoding UTF8 -LiteralPath $file | ConvertFrom-Json }
    return $null
}

function Write-State($dir, $state) {
    # UTF-8: the paths can have any user name.
    $state | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dir $StateName) -Encoding UTF8
}

function Find-Maya {
    if ($MayaDir) { $dirs = @($MayaDir) } else {
        $dirs = @()
        $key = "HKLM:\SOFTWARE\Autodesk\Maya\$MayaVersion\Setup\InstallPath"
        $reg = Get-ItemProperty $key -ErrorAction SilentlyContinue
        if ($reg -and $reg.PSObject.Properties['MAYA_INSTALL_LOCATION']) { $dirs += $reg.MAYA_INSTALL_LOCATION }
        $dirs += Join-Path $env:ProgramFiles "Autodesk\Maya$MayaVersion"
    }
    foreach ($dir in $dirs) {
        if (Test-Path -LiteralPath (Join-Path $dir 'bin\maya.exe')) { return (Resolve-Path -LiteralPath $dir).Path.TrimEnd('\') }
    }
    Fail ("Maya $MayaVersion was not found (looked in: $($dirs -join ', ')).`n" +
          "If it is installed somewhere else, run: install.bat -MayaDir `"<Maya folder>`"")
}

function Test-MayaUsd {
    # The MayaUSD installer registers its module here; its first line holds the USD folders.
    $mod = $MayaUsdMod
    if (-not $mod) { $mod = Join-Path $env:CommonProgramFiles "Autodesk Shared\Modules\Maya\$MayaVersion\mayausd.mod" }
    if (-not (Test-Path -LiteralPath $mod)) {
        Fail ("MayaUSD for Maya $MayaVersion is not installed ($mod is missing).`n" +
              "Install MayaUSD $MayaUsdVersion ($MayaUsdUrl) and run this again.")
    }
    $text = Get-Content -LiteralPath $mod
    $version = ($text | Select-String '^MAYAUSD_VERSION=(.+)$' | Select-Object -First 1)
    $version = if ($version) { $version.Matches[0].Groups[1].Value.Trim() } else { '?' }
    if ($version -ne $MayaUsdVersion) {
        # Allowed: another MayaUSD with the same USD folder may still load the delegate.
        Write-Host ("WARNING: MayaUSD $version is installed; this Cycles build was made for MayaUSD $MayaUsdVersion`n" +
                    "(it uses MayaUSD's own USD $UsdVersion libraries). Maya may fail to load Cycles or crash.`n" +
                    "If it does, install MayaUSD $MayaUsdVersion ($MayaUsdUrl).") -ForegroundColor Yellow
    }
    $line = $text | Select-String '^\+ USD (?:%MULTI_USD_VERSION%|[\d.]+) (.+)$' | Select-Object -First 1
    $usd = if ($line) { $line.Matches[0].Groups[1].Value.Trim() -replace '%MULTI_USD_VERSION%', $UsdVersion } else { '' }
    # Maya 2027's MayaUSD has one USD folder: its module file tells the version.
    $single = $text | Select-String '^\+ USD ([\d.]+) ' | Select-Object -First 1
    if ($single -and $single.Matches[0].Groups[1].Value -ne $UsdVersion) {
        Fail "MayaUSD $version has USD $($single.Matches[0].Groups[1].Value), this build needs USD $UsdVersion. Install MayaUSD $MayaUsdVersion ($MayaUsdUrl)."
    }
    if (-not $usd -or -not (Test-Path -LiteralPath $usd)) {
        Fail "MayaUSD $version has no USD $UsdVersion folder ($usd). Install MayaUSD $MayaUsdVersion ($MayaUsdUrl)."
    }
    Say "MayaUSD $version with USD $UsdVersion found."
}

function Show-Gpu {
    # Information only: without a supported NVIDIA GPU, Cycles renders on the CPU.
    $smi = Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'
    $gpus = @()
    if (Test-Path -LiteralPath $smi) {
        try { $gpus = @(& $smi --query-gpu=name,driver_version,compute_cap --format=csv,noheader 2>$null | Where-Object { $_ }) } catch { }
    }
    if (-not $gpus) {
        $names = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue |
                   Where-Object { $_.Name -like '*NVIDIA*' } | ForEach-Object { $_.Name })
        if ($names) { Say "GPU: $($names -join ', ') (driver version unknown: nvidia-smi not found)." }
        else { Say 'GPU: no NVIDIA GPU found. Cycles will render on the CPU, which is slower.' }
        return
    }
    foreach ($gpu in $gpus) {
        $parts = @($gpu -split ',\s*') + @('', '', '')
        $name, $driver, $cap = $parts[0], $parts[1], $parts[2]
        $note = 'GPU rendering (OptiX) supported.'
        $capVersion = $null
        if (-not [version]::TryParse($cap, [ref]$capVersion)) { $capVersion = $null }
        $driverVersion = $null
        if (-not [version]::TryParse($driver, [ref]$driverVersion)) { $driverVersion = $null }
        if ($capVersion -and $capVersion -lt [version]'7.5') {
            $note = 'too old for the GPU kernels (RTX 20 series or newer needed): Cycles renders on the CPU.'
        } elseif ($driverVersion -and $driverVersion -lt $MinDriver) {
            $note = "driver too old for GPU rendering: update to NVIDIA driver $($MinDriver.Major) or newer (until then Cycles renders on the CPU)."
        }
        Say "GPU: $name, driver $driver - $note"
    }
}

function New-Shortcut($path, $maya, $dir) {
    $shell = New-Object -ComObject WScript.Shell
    # WScript.Shell cannot save to a path with letters outside the system code page: save here, then move.
    $file = Join-Path $dir 'shortcut.lnk'
    $lnk = $shell.CreateShortcut($file)
    $lnk.TargetPath = "$maya\bin\maya.exe"
    # Maya 2026 needs MayaUSD's USD 0.25.5 (it starts with 0.24.11); the plug-in also loads mayaHydra.
    # -log: Maya's output window in a file, for bug reports (README.txt).
    $lnk.Arguments = "$UsdArgs-command `"evalDeferred(\`"loadPlugin -quiet maCycles\`")`" -log `"$dir\maya_output.txt`""
    $lnk.WorkingDirectory = "$maya\bin"
    $lnk.IconLocation = "$maya\bin\maya.exe,0"
    $lnk.Description = "Maya $MayaVersion with USD $UsdVersion and Cycles (maCycles)"
    $lnk.Save()
    Move-Item -Force -LiteralPath $file $path
}

function Get-ShortcutPaths {
    if ($ShortcutDir) { return @(Join-Path $ShortcutDir $ShortcutName) }
    return @((Join-Path ([Environment]::GetFolderPath('Desktop')) $ShortcutName),
             (Join-Path ([Environment]::GetFolderPath('Programs')) $ShortcutName))
}

function Invoke-Uninstall {
    $dir = $InstallDir
    if (-not $dir) {
        # uninstall.bat in the install folder, else the default folder.
        $dir = if (Read-State $PSScriptRoot) { $PSScriptRoot } else { Join-Path $env:LOCALAPPDATA $DefaultName }
    }
    $state = Read-State $dir
    if (-not $state) { Fail "No maCycles installation in $dir (no $StateName). Pass -InstallDir `"<folder>`"." }
    if (Test-InUse $dir) { Fail 'Close Maya first: it is using Cycles.' }
    Say "Uninstalling maCycles from $dir"
    foreach ($path in @($state.files)) { Restore-Original $path $dir }
    Set-Location $env:TEMP  # not inside the folder that is removed
    Remove-Item -Recurse -Force -LiteralPath $dir
    Say "  removed: $dir"
    Say ''
    Say 'maCycles is uninstalled.'
}

function Invoke-Install {
    $source = $PSScriptRoot
    $payload = @(Get-ChildItem -LiteralPath $source -Directory -Filter 'usd-*' |
                 Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'hydra\hdCycles.dll') })
    if (-not $payload) { Fail "This folder has no usd-*\hydra\hdCycles.dll: run install.bat from the unzipped package." }
    # The version of the build (src/hydra/maya/maCycles.mod).
    $m = Select-String -LiteralPath (Join-Path $payload[0].FullName 'maCycles.mod') -Pattern 'maCycles (\S+)'
    $moduleVersion = $m.Matches[0].Groups[1].Value

    Say "maCycles $moduleVersion - Cycles for Maya $MayaVersion"
    Say ''
    $maya = Find-Maya
    Say "Maya $MayaVersion found: $maya"
    Test-MayaUsd
    Show-Gpu
    Say ''

    $dir = $InstallDir
    if (-not $dir) {
        $default = Join-Path $env:LOCALAPPDATA $DefaultName
        # A Windows user name with other letters: see below.
        if ($default -match $NotPlain) { $default = "$env:SystemDrive\$DefaultName" }
        $answer = Read-Host "Install folder (press Enter for $default)"
        $answer = "$answer".Trim().Trim('"')
        $dir = if ($answer) { $answer } else { $default }
    }
    $dir = [IO.Path]::GetFullPath($dir).TrimEnd('\')
    # Maya reads module files as plain text: keep paths ASCII.
    if ($dir -match $NotPlain) { Fail "Choose a folder whose path has only plain English letters (for example C:\maCycles), not: $dir" }
    if (Test-Path -LiteralPath (Join-Path $dir $OtherUsd)) {
        # Each Maya version has its own files, settings and uninstaller.
        $dir = "$dir-$MayaVersion"
        Say "That folder has Cycles for another Maya version. Using $dir instead."
    }
    $old = Read-State $dir
    if ((Test-Path -LiteralPath $dir) -and -not $old -and @(Get-ChildItem -Force -LiteralPath $dir).Count) {
        Fail "$dir is not empty and is not a maCycles installation. Choose a new or empty folder."
    }
    if (Test-InUse $dir) { Fail 'Close Maya first: it is using Cycles from this folder.' }
    $state = [pscustomobject]@{
        version = $moduleVersion; maya = $maya; installed = (Get-Date -Format 's')
        files = @(if ($old) { $old.files })
    }

    # 1. Files
    $sameFolder = [IO.Path]::GetFullPath($source).TrimEnd('\') -eq $dir
    if (-not $sameFolder) {
        Say "Copying to $dir ..."
        New-Item -ItemType Directory -Force $dir | Out-Null
        # First: after an interrupted copy the installer can run again and the uninstaller works.
        Write-State $dir $state
        # Replace an older version completely (no stale DLLs).
        Get-ChildItem -LiteralPath $dir -Directory | Where-Object { $_.Name -like 'usd-*' -or $_.Name -eq 'licenses' } |
            Remove-Item -Recurse -Force
        Get-ChildItem -LiteralPath $source | Where-Object { $_.Name -ne $StateName } |
            Copy-Item -Destination $dir -Recurse -Force
        # Files from a downloaded zip are marked as from the internet.
        Get-ChildItem -LiteralPath $dir -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
    }

    # 2. Maya module, for this Maya version only.
    $modules = Join-Path (Get-MayaAppDir) 'modules'
    $modFile = Join-Path $modules $ModName
    New-Item -ItemType Directory -Force $modules | Out-Null
    Save-Original $modFile $dir
    $root = $dir -replace '\\', '/'
    Set-Content -LiteralPath $modFile -Encoding ascii -Value @(
        "+ MAYAVERSION:$MayaVersion PLATFORM:win64 maCycles $moduleVersion $root/$ModFolder"
        'PXR_PLUGINPATH_NAME+:=hydra'
        'PATH+:=.'
        'PXR_MTLX_PLUGIN_SEARCH_PATHS+:=mtlx'
        # Render.exe reads it before -usdVersion sets MULTI_USD_VERSION: not relative to the folder above.
        "MAYA_RENDER_DESC_PATH+=$root/usd-$UsdVersion/renderDesc"
        # mayaHydra 0.8 sends the Maya camera without its film fit and overscan: use the viewport's matrices.
        if ($MayaVersion -eq '2027') { 'MAYA_HYDRA_USE_CAMERA_PRIM=0' }
    )
    Say "Maya module: $modFile"

    # 3. Shortcuts
    $files = @($modFile)
    foreach ($lnk in Get-ShortcutPaths) {
        New-Item -ItemType Directory -Force (Split-Path $lnk) | Out-Null
        Save-Original $lnk $dir
        New-Shortcut $lnk $maya $dir
        $files += $lnk
        Say "Shortcut: $lnk"
    }

    $state.files = $files
    Write-State $dir $state

    Say ''
    Say "maCycles is installed. Start Maya with the `"Maya $MayaVersion (Cycles)`" shortcut, then choose"
    Say 'Renderer > (Technology Preview) Hydra Cycles in a viewport (see README.txt).'
    Say "To uninstall: run uninstall.bat in $dir"
}

if ($Uninstall) { Invoke-Uninstall } else { Invoke-Install }
