@echo off
cd /d "%~dp0"
python -m venv .venv || goto :error
.venv\Scripts\python -m pip install -r requirements.txt pyinstaller || goto :error
.venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin --hidden-import pystray._win32 --name RamOptimizer main.py || goto :error
echo.
echo Termine : dist\RamOptimizer.exe
pause
exit /b 0
:error
echo.
echo La construction a echoue. Lisez le message ci-dessus.
pause
exit /b 1
