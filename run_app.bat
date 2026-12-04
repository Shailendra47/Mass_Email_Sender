@echo off
echo ===================================================
echo Starting Profilent Mass Mail Sender & Mailmerge Console
echo ===================================================
echo.
echo Login Credentials:
echo   Username: Admin
echo   Password: PPL123
echo.
echo Local URL:  http://localhost:8080
echo Ngrok Mode: Run run_with_ngrok.bat or toggle Ngrok inside the web UI
echo.
python app.py --port 8080
pause
