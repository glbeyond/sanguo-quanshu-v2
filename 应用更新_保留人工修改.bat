@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在安全应用三国全书 V2 更新（保留你原有的 edits\ 人工修改与 media\ 图片）...
python tools\apply_update.py
echo.
echo 更新完成！可以双击 启动编辑器.bat 或直接打开 site\index.html 浏览。
pause
