@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动《三国全书 V2》本地编辑台...
echo 启动后浏览器会自动打开 http://127.0.0.1:8785/
start "" http://127.0.0.1:8785/
py -3 tools\editor_server.py --host 127.0.0.1 --port 8785 || python tools\editor_server.py --host 127.0.0.1 --port 8785
pause
