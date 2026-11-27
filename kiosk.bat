@echo off
rem 행사용: 전체화면으로 실행. 바탕화면에 이 파일의 바로가기를 만들어 두세요.
cd /d "%~dp0"
call run.bat --kiosk %*
