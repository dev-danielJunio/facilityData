#!/bin/bash
echo "Instalando dependências..."
pip install -r requirements.txt -q
echo ""
echo "Iniciando servidor... O navegador vai abrir automaticamente."
echo "Para encerrar, pressione CTRL+C"
echo ""
python3 app.py
