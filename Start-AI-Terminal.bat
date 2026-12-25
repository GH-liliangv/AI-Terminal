@echo off
setlocal
cd /d "%~dp0"

if not exist "config.json" (
    if exist "config.example.json" (
        copy /Y "config.example.json" "config.json" >nul
        echo.
        echo ===== AI-Terminal 首次配置 =====
        echo 已创建 config.json。
        echo 请在记事本中填写 llm.api_key，然后保存并关闭。
        notepad.exe "config.json"
        echo.
        echo 配置完成后，请重新运行本启动脚本。
        echo.
        pause
        exit /b
    )
)

AI-Terminal.exe %*
