"""Instala o que falta e sobe o Procurador de Imóveis (aluguel e venda). Não
rode direto — use instalar_e_rodar.bat (Windows) ou ./instalar_e_rodar.sh
(Mac/Linux), que preparam o Python antes de chamar este script.

Fora do computador original (onde o systemd cuida disso), é este script que
faz o papel dos timers: enquanto a janela estiver aberta, ele roda as buscas
de aluguel e venda e os jobs de completar fotos/descrição de tempo em tempo."""
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime

from procurador.nucleo import caminhos

DIR = str(caminhos.RAIZ)  # raiz do repositório; os dados vão pra dados/ (caminhos.arquivo)
PORTA = 8001

# (módulo, intervalo em minutos, atraso da 1ª execução em minutos) — mesmos
# intervalos dos timers do systemd descritos no README
AGENDA = [
    ("procurador.jobs.aluguel", 60, 0),
    ("procurador.jobs.venda", 180, 0),
    ("procurador.jobs.olx_completar", 20, 20),
    ("procurador.jobs.completar_venda", 30, 30),
]
# igual aos timers: de madrugada não busca nada
HORA_INICIO, HORA_FIM = 5, 23


def rodar(*args):
    print("  $", " ".join(args))
    subprocess.run(args, check=True, cwd=DIR)


def instalar_dependencias(sistema):
    print("==> instalando as dependências Python (beautifulsoup4, lxml, playwright)")
    rodar(sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "pip")
    rodar(sys.executable, "-m", "pip", "install", "--quiet", "-r", os.path.join(DIR, "requirements.txt"))

    print("\n==> baixando o navegador do Playwright (Chromium) — só na primeira vez, pode demorar")
    if sistema == "Linux":
        # --with-deps também instala as bibliotecas de sistema que o Chromium
        # precisa (via apt) — só funciona em distros baseadas em apt/Debian, então
        # não é fatal se falhar (pode já ter tudo, ou ser outra distro).
        try:
            rodar(sys.executable, "-m", "playwright", "install", "--with-deps", "chromium")
        except subprocess.CalledProcessError:
            print("    não consegui instalar as dependências de sistema automaticamente "
                  "(normal fora de distros baseadas em apt) — tentando só o navegador...")
            rodar(sys.executable, "-m", "playwright", "install", "chromium")
    else:
        rodar(sys.executable, "-m", "playwright", "install", "chromium")


def garantir_tela_virtual(sistema):
    """O DF Imóveis só atende um navegador com janela. Sem tela (servidor, WSL, contêiner) o sistema
    usa o Xvfb, uma tela virtual sem janela: instala se faltar (apt) ou diz como fazer."""
    import shutil
    if sistema != "Linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or shutil.which("Xvfb"):
        return
    print("\n==> este computador não tem tela: o DF Imóveis precisa dela, então vou instalar o Xvfb (tela virtual, sem janela)")
    if shutil.which("apt-get"):
        try:
            rodar("sudo", "apt-get", "install", "-y", "xvfb")
            return
        except (subprocess.CalledProcessError, OSError):
            pass
    print("    não consegui instalar o Xvfb sozinho. Instale o pacote 'xvfb' da sua distro; sem ele o DF Imóveis "
          "fica de fora (o resto funciona normalmente).")


def preparar_paginas():
    """Gera anuncios.html e anuncios_venda.html já na instalação (vazias, se for
    a primeira vez) — senão os links entre as páginas dão 404 até a primeira
    busca de cada modo terminar."""
    sys.path.insert(0, DIR)
    from procurador.web.gerar_pagina import gerar
    from procurador.nucleo.store import salvar_todos

    for csv_nome in ("anuncios.csv", "anuncios_venda.csv"):
        caminho = caminhos.arquivo(csv_nome)
        if not os.path.exists(caminho):
            salvar_todos(caminho, [])

    gerar()
    gerar(
        caminho_csv=caminhos.arquivo("anuncios_venda.csv"),
        caminho_html=caminhos.arquivo("anuncios_venda.html"),
        titulo_pagina="Procurador de Imóveis à Venda",
        link_config="/configuracao_venda.html",
        link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
        mostrar_filtro_tipo=True,
        mostrar_filtro_financiamento=True,
    )


def porta_ocupada():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORTA)) == 0


def agendador():
    """Roda um job por vez (assim eles nunca disputam a trava do CSV entre si)."""
    agora = time.time()
    proxima = {script: agora + atraso * 60 for script, _, atraso in AGENDA}
    ja_rodou = set()
    while True:
        for script, intervalo, _ in AGENDA:
            if time.time() < proxima[script]:
                continue
            # a 1ª execução de cada um roda mesmo de madrugada — quem acabou de
            # instalar não deveria esperar até as 5h pra ver algum anúncio
            if script in ja_rodou and not HORA_INICIO <= datetime.now().hour <= HORA_FIM:
                continue
            ja_rodou.add(script)
            print(f"\n[{datetime.now():%H:%M}] rodando {script}...")
            subprocess.run([sys.executable, "-m", script], cwd=DIR)
            proxima[script] = time.time() + intervalo * 60
        time.sleep(30)


def main():
    sistema = platform.system()
    nomes = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}
    print(f"Sistema detectado: {nomes.get(sistema, sistema)} ({platform.machine()})\n")

    primeira_vez = not os.path.exists(caminhos.arquivo("config.json"))

    instalar_dependencias(sistema)

    garantir_tela_virtual(sistema)

    print("\n==> preparando as páginas (aluguel e venda)")
    preparar_paginas()

    if porta_ocupada():
        print(f"\n==> já tem um Procurador rodando em http://localhost:{PORTA} — só vou abrir o navegador")
        webbrowser.open(f"http://localhost:{PORTA}/anuncios.html")
        return

    print(f"\n==> subindo o servidor em http://localhost:{PORTA}")
    servidor = subprocess.Popen([sys.executable, "-m", "procurador.web.servidor"], cwd=DIR)
    time.sleep(1.5)

    if primeira_vez:
        print("==> abrindo o navegador na página de configuração")
        webbrowser.open(f"http://localhost:{PORTA}/configuracao.html")
    else:
        webbrowser.open(f"http://localhost:{PORTA}/anuncios.html")

    print(
        "\nPronto! Páginas:\n"
        f"  Aluguel: http://localhost:{PORTA}/anuncios.html\n"
        f"  Venda:   http://localhost:{PORTA}/anuncios_venda.html\n"
        "(cada uma tem um link \"⚙ Configuração\" pra ajustar preço, quartos etc.)\n"
        "\n"
        "As buscas rodam sozinhas enquanto esta janela estiver aberta: aluguel de "
        "hora em hora, venda de 3 em 3 horas (das 5h às 23h). A primeira de cada "
        "uma começa agora e demora — a lista vai se preenchendo conforme termina.\n"
        "\n"
        "Sobre o DF Imóveis: o site barra navegação automática e o sistema NÃO contorna isso. Ele entrega só a "
        "primeira página por tentativa, então a cobertura desse portal é parcial. As páginas avisam quando isso "
        "acontece. Para a lista completa, use o botão de importação em "
        f"http://localhost:{PORTA}/dfimoveis_receber.html (você navega no seu navegador, o sistema lê).\n"
        "\n"
        "Deixe esta janela aberta enquanto estiver usando. Pra fechar tudo, feche "
        "a janela ou aperte Ctrl+C.\n"
        "Pra abrir de novo depois, rode o mesmo instalador — da segunda vez em "
        "diante é rápido, ele só confere que está tudo certo e já sobe direto.\n"
    )

    threading.Thread(target=agendador, daemon=True).start()
    try:
        servidor.wait()
    except KeyboardInterrupt:
        servidor.terminate()


if __name__ == "__main__":
    main()
