param([Parameter(Mandatory=$true)][string]$Game,[string]$Output="$PSScriptRoot\build")
$ErrorActionPreference='Stop'
$Managed=Join-Path $Game '7DaysToDie_Data\Managed'
$Harmony=Join-Path $Game 'Mods\0_TFP_Harmony\0Harmony.dll'
$Compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$null=New-Item -ItemType Directory -Path $Output -Force
$Refs=@('mscorlib','System','System.Core','netstandard','LogLibrary','Assembly-CSharp','Assembly-CSharp-firstpass','UnityEngine','UnityEngine.CoreModule') | ForEach-Object { "/reference:$Managed\$_.dll" }
& $Compiler /nologo /noconfig /nostdlib+ /target:library /optimize+ /codepage:65001 "/out:$Output\NuanxiChat.dll" @Refs "/reference:$Harmony" "$PSScriptRoot\ChatWire.cs" "$PSScriptRoot\NuanxiChat.cs"
if($LASTEXITCODE -ne 0){throw "Build failed: $LASTEXITCODE"}
Copy-Item -LiteralPath "$PSScriptRoot\ModInfo.xml" -Destination $Output -Force
