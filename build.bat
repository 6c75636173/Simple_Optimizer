@echo off
cd /d "%~dp0"
if exist build_tmp rmdir /s /q build_tmp
if exist dist rmdir /s /q dist
echo [1/3] Construction du programme...
dotnet publish RamOptimizer\RamOptimizer.csproj -c Release -r win-x64 -p:Platform=x64 --self-contained -o build_tmp\app || goto :error
echo [2/3] Empaquetage...
powershell -NoProfile -Command "Compress-Archive -Path 'build_tmp\app\*' -DestinationPath 'Launcher\payload.zip' -Force" || goto :error
echo [3/3] Creation de l'exe unique...
dotnet publish Launcher\Launcher.csproj -c Release -r win-x64 -o dist || goto :error
echo.
echo Termine : dist\RamOptimizer.exe  (un seul fichier)
pause
exit /b 0
:error
echo.
echo La construction a echoue. Copiez le message d'erreur ci-dessus.
pause
exit /b 1
