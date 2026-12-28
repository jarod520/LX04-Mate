param([Parameter(Mandatory)][string]$Jdk,[Parameter(Mandatory)][string]$AndroidJar,
      [Parameter(Mandatory)][string]$D8Jar,[Parameter(Mandatory)][string]$Out)
$ErrorActionPreference='Stop'
New-Item -ItemType Directory -Path "$Out/classes" -Force | Out-Null
& "$Jdk/bin/javac.exe" --release 8 -encoding UTF-8 -classpath $AndroidJar -d "$Out/classes" "$PSScriptRoot/DisplayPolicy.java" "$PSScriptRoot/PolicyTest.java" "$PSScriptRoot/ClockPage.java" "$PSScriptRoot/Captions.java" "$PSScriptRoot/InstalledUi.java" "$PSScriptRoot/MateScreen.java"
if ($LASTEXITCODE) {throw 'javac failed'}
& "$Jdk/bin/java.exe" -cp "$Out/classes" mate.screen.PolicyTest
if ($LASTEXITCODE) {throw 'Policy tests failed'}
$classes=(Get-ChildItem "$Out/classes/mate/screen/*.class" | Where-Object Name -Match '^(ClockPage|Captions|DisplayPolicy|InstalledUi|MateScreen)(\$[^.]+)?\.class$').FullName
& "$Jdk/bin/java.exe" -cp $D8Jar com.android.tools.r8.D8 --min-api 27 --lib $AndroidJar --output "$Out/viewer.zip" $classes
if ($LASTEXITCODE) {throw 'D8 failed'}
Get-FileHash "$Out/viewer.zip"
