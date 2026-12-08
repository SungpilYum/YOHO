param(
    [Parameter(Mandatory)][string]$Application,
    [Parameter(Mandatory)][string]$Audio,
    [Parameter(Mandatory)][string]$Results,
    [Parameter(Mandatory)][ValidateSet('cpu','cuda')][string]$ExpectedDevice,
    [string]$PackageFamily
)
$ErrorActionPreference='Stop'
$exe=(Resolve-Path -LiteralPath $Application).Path
$sample=(Resolve-Path -LiteralPath $Audio).Path
$out=(New-Item -ItemType Directory -Force -Path $Results).FullName
$env:YOHO_DEVICE='auto'
foreach ($model in 'moss-only','turbo-pyannote-er') {
    $report=Join-Path $out "$model.json"
    $txt=Join-Path $out "$model.txt"
    if ((Test-Path $report) -or (Test-Path $txt)) { throw "Use a fresh output directory: $out" }
    $arguments="--benchmark-moss `"$sample`" `"$report`" --model $model --device auto --runs 1 --language en --export-txt `"$txt`""
    if ($PackageFamily) {
        Invoke-CommandInDesktopPackage -PackageFamilyName $PackageFamily -AppId YOHO -Command $exe -Args $arguments
    } else {
        $process=Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -PassThru
    }
    $deadline=(Get-Date).AddMinutes(18)
    while (!(Test-Path -LiteralPath $report)) {
        if (!$PackageFamily -and $process.HasExited) {throw "YOHO exited with code $($process.ExitCode)"}
        if ((Get-Date) -gt $deadline) {throw "Timed out waiting for $model"}
        Start-Sleep -Seconds 2
    }
    $r=Get-Content -Raw -Encoding utf8 $report | ConvertFrom-Json
    if (!$r.ok -or $r.device -ne $ExpectedDevice -or $r.runs[0].backends.asr.device -ne $ExpectedDevice -or
        $r.runs[0].rows -lt 1) { throw "Unexpected inference result: $(Get-Content -Raw $report)" }
    $transcript=Get-Content -Raw -Encoding utf8 $txt
    if ($transcript -notmatch 'pencil|black lead|steady green|clothes|lodging|sweet girl') {
        throw "TXT did not contain recognizable speech from the public test recording"
    }
    Write-Output "$model : $($r.hardware), $($r.device), $($r.runs[0].rows) rows, $($r.runs[0].total_s) seconds, $txt"
}
