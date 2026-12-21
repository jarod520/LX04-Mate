param([string]$Compiler='clang',[string]$OutFile="$PSScriptRoot/gate-r23b-rebuilt")
$ErrorActionPreference='Stop'
& $Compiler --target=armv7a-linux-androideabi27 -O3 -mfpu=neon "-I$PSScriptRoot" "$PSScriptRoot/gate5.c" "$PSScriptRoot/verify11.c" "$PSScriptRoot/temporal11.c" "$PSScriptRoot/complete12.c" "$PSScriptRoot/fbank.c" -lm -ldl -pthread -o $OutFile
if($LASTEXITCODE){throw 'Build failed'}
Get-FileHash $OutFile
