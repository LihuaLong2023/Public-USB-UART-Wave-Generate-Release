@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/3] 安装依赖 pyserial / pyinstaller ...
python -m pip install --disable-pip-version-check --quiet pyserial pyinstaller
if errorlevel 1 goto :fail

echo [2/3] 打包单文件 exe ...
python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
  --name "USB-UART-Tool" ^
  --hidden-import serial.tools.list_ports ^
  usb_uart_tool.py
if errorlevel 1 goto :fail

echo.
echo [3/3] 完成：dist\USB-UART-Tool.exe（绿色单文件，双击即用）
echo      配置文件 usb_uart_config.json 会生成在 exe 同目录。
echo.
pause
exit /b 0

:fail
echo.
echo 打包失败，请查看上面的错误信息。
pause
exit /b 1
