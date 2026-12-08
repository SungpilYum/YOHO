param(
    [Parameter(Position=0)][ValidateSet('setup','run','test','verify','build')][string]$Command='run',
    [ValidateSet('cpu','nvidia')][string]$Backend,
    [switch]$Installer,
    [switch]$Expressions,
    [switch]$Smoke
)
$ErrorActionPreference='Stop'
$env:PYTHONUTF8='1'
$launcher=Get-Command py -ErrorAction SilentlyContinue
if($launcher){$python=$launcher.Source;$prefix=@('-3.13')}
else {
    $launcher=Get-Command python -ErrorAction SilentlyContinue
    if(-not $launcher){throw 'Install Python 3.13 (64-bit) from python.org first.'}
    $python=$launcher.Source;$prefix=@()
}
$arguments=@((Join-Path $PSScriptRoot 'bootstrap.py'),$Command)
if($Backend){$arguments+=@('--backend',$Backend)}
if($Installer){$arguments+='--installer'}
if($Expressions){$arguments+='--expressions'}
if($Smoke){$arguments+='--smoke'}
& $python @prefix @arguments
exit $LASTEXITCODE
