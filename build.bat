@echo off
cd /d "%~dp0RamOptimizer"
dotnet publish RamOptimizer.csproj -c Release -r win-x64 -p:Platform=x64 --self-contained || goto :error
echo.
echo Termine. Le programme se trouve dans :
echo   RamOptimizer\bin\x64\Release\net8.0-windows10.0.19041.0\win-x64\publish\RamOptimizer.exe
pause
exit /b 0
:error
echo.
echo La construction a echoue. Copiez le message d'erreur ci-dessus.
pause
exit /b 1
