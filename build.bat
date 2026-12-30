@echo off
cd /d "%~dp0"
if exist build_tmp rmdir /s /q build_tmp
if exist dist rmdir /s /q dist
echo [1/4] Construction du programme...
dotnet publish RamOptimizer\RamOptimizer.csproj -c Release -r win-x64 -p:Platform=x64 --self-contained -o build_tmp\app || goto :error
echo [2/4] Empaquetage...
powershell -NoProfile -Command "Compress-Archive -Path 'build_tmp\app\*' -DestinationPath 'Launcher\payload.zip' -Force" || goto :error
echo [3/4] Creation de l'exe unique...
dotnet publish Launcher\Launcher.csproj -c Release -r win-x64 -o dist || goto :error
echo [4/4] Installateur (necessite Inno Setup, facultatif)...
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" ( "%ISCC%" installer.iss || goto :error ) else echo Inno Setup n'est pas installe : installateur ignore. Pour l'obtenir : winget install JRSoftware.InnoSetup
echo.
echo Termine : dist\RamOptimizer.exe (un seul fichier)
if exist dist\RamOptimizer-Setup.exe echo           dist\RamOptimizer-Setup.exe (installateur)
pause
exit /b 0
:error
echo.
echo La construction a echoue. Copiez le message d'erreur ci-dessus.
pause
exit /b 1
