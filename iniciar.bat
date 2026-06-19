@echo off
echo Instalando dependencias...
pip install -r requirements.txt -q
echo.
echo Iniciando servidor... O navegador vai abrir automaticamente.
echo Para encerrar, feche esta janela ou pressione CTRL+C
echo.
python app.py
pause
