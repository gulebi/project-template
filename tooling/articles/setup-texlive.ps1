# GitHub-hosted Windows runners provide Tahoma and Consolas; keep the PDF fonts.
$ErrorActionPreference = 'Stop'
if (-not $env:RUNNER_TEMP -or -not $env:GITHUB_PATH) { throw 'Run this helper inside a GitHub Actions job' }
$taskTexRoot = Join-Path $env:RUNNER_TEMP 'article-texlive'
$taskBin = Join-Path $taskTexRoot 'bin\windows'
if (-not (Test-Path -LiteralPath (Join-Path $taskBin 'make4ht.exe'))) {
    $taskInstallerRoot = Join-Path $env:RUNNER_TEMP 'article-texlive-installer'
    New-Item -ItemType Directory -Path $taskInstallerRoot -Force | Out-Null
    $taskArchive = Join-Path $taskInstallerRoot 'install-tl.zip'
    Invoke-WebRequest -Uri 'https://mirror.ctan.org/systems/texlive/tlnet/install-tl.zip' -OutFile $taskArchive
    Expand-Archive -LiteralPath $taskArchive -DestinationPath $taskInstallerRoot -Force
    $taskInstaller = Get-ChildItem -LiteralPath $taskInstallerRoot -Directory -Filter 'install-tl-*' | Select-Object -First 1
    if (-not $taskInstaller) { throw 'The official TeX Live installer was not found' }
    $taskTexPath = $taskTexRoot.Replace('\', '/')
    $taskProfile = Join-Path $taskInstallerRoot 'article.profile'
    @"
selected_scheme scheme-small
TEXDIR $taskTexPath
TEXMFLOCAL $taskTexPath/texmf-local
TEXMFSYSCONFIG $taskTexPath/texmf-config
TEXMFSYSVAR $taskTexPath/texmf-var
instopt_adjustpath 0
tlpdbopt_install_docfiles 0
tlpdbopt_install_srcfiles 0
"@ | Set-Content -LiteralPath $taskProfile -Encoding utf8NoBOM
    # The Windows launcher selects TeX Live's bundled Perl and Windows modules.
    # A bare `perl install-tl` can pick Strawberry Perl without Win32::Shortcut.
    $taskLauncher = Join-Path $taskInstaller.FullName 'install-tl-windows.bat'
    if (-not (Test-Path -LiteralPath $taskLauncher)) { throw 'The TeX Live Windows launcher was not found' }
    & $taskLauncher -no-gui -no-interaction -profile $taskProfile
    if ($LASTEXITCODE -ne 0) { throw 'TeX Live installation failed' }
    $env:PATH = $taskBin + [IO.Path]::PathSeparator + $env:PATH
    & (Join-Path $taskBin 'tlmgr.bat') install collection-langcyrillic collection-xetex make4ht tex4ht luaxml lualibs latexmk geometry hyperref amsmath amsfonts
    if ($LASTEXITCODE -ne 0) { throw 'TeX Live package installation failed' }
}
$taskBin | Out-File -LiteralPath $env:GITHUB_PATH -Encoding utf8 -Append
foreach ($taskFont in @('tahoma.ttf', 'tahomabd.ttf', 'consola.ttf')) {
    if (-not (Test-Path -LiteralPath (Join-Path $env:WINDIR ('Fonts\' + $taskFont)))) {
        throw "Required PDF font is missing on the runner: $taskFont"
    }
}
& (Join-Path $taskBin 'make4ht.exe') --version
if ($LASTEXITCODE -ne 0) { throw 'make4ht is not available' }
