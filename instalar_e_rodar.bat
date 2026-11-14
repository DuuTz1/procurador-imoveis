@echo off
rem Instala tudo e sobe o Procurador de Imoveis (Windows).
rem Uso: de dois cliques neste arquivo.
setlocal
cd /d "%~dp0"
title Procurador de Imoveis
set PYTHONUTF8=1

echo Procurando o Python (3.10 ou mais novo) neste computador...
call :achar_python
if defined PY goto tem_python

echo.
echo Nao encontrei o Python 3.10 ou mais novo.
where winget >nul 2>nul
if errorlevel 1 goto sem_winget

echo Instalando o Python 3.12 pelo winget (pode pedir permissao)...
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
rem o winget nao atualiza o PATH desta janela, entao procura tambem no lugar padrao
call :achar_python
if defined PY goto tem_python
if not exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" goto sem_winget
set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
goto tem_python

:sem_winget
echo.
echo Nao consegui instalar o Python sozinho.
echo Abrindo a pagina de download... instale e MARQUE a opcao
echo "Add python.exe to PATH" durante a instalacao, depois rode
echo este arquivo (instalar_e_rodar.bat) de novo.
start https://www.python.org/downloads/
pause
exit /b 1

:tem_python
if exist ".venv\Scripts\python.exe" goto tem_venv
echo Criando o ambiente Python isolado deste programa (.venv)...
if exist .venv rmdir /s /q .venv
%PY% -m venv .venv
if errorlevel 1 (
    echo Nao consegui criar o ambiente Python ^(.venv^).
    pause
    exit /b 1
)

:tem_venv
echo.
echo Instalando o que falta e subindo o programa...
echo.
".venv\Scripts\python.exe" instalar.py
pause
exit /b 0

rem Poe em PY o primeiro Python 3.10+ que achar (py launcher ou python no PATH).
rem Testa rodando de verdade porque o "python" da Microsoft Store e so um atalho
rem que abre a loja.
:achar_python
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    exit /b 0
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
exit /b 0
