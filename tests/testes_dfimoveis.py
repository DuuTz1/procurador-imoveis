"""DF Imóveis: tela virtual quando não há tela, e o aviso nas páginas sobre o estado dele.
Usa um Xvfb FALSO (script) e arquivos temporários: não precisa de Xvfb, navegador nem rede.
Rodar: python -m tests.testes_dfimoveis"""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from procurador.nucleo import estado_fontes, execucoes, store
from procurador.portais import dfimoveis_scraper as df
from procurador.web import gerar_pagina


def _fake_xvfb(pasta, saida="97", dormir=60):
    caminho = os.path.join(pasta, "Xvfb")
    with open(caminho, "w") as f:
        f.write(f'#!/bin/sh\necho $$ > "{pasta}/pid"\n' + (f"echo {saida}\n" if saida else "") + f"exec sleep {dormir}\n")
    os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IEXEC)
    return caminho


class TestesTelaVirtual(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.vazia = tempfile.mkdtemp()  # PATH sem Xvfb

    def _com(self, display=None, path=None, plataforma="linux"):
        """Ambiente controlado: sem DISPLAY/WAYLAND (a menos que pedido), PATH só com a pasta dada."""
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        if display:
            env["DISPLAY"] = display
        env["PATH"] = path if path is not None else self.vazia
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        stack.enter_context(mock.patch.object(df.sys, "platform", plataforma))
        self.addCleanup(stack.close)

    def _pid(self):
        with open(os.path.join(self.tmp, "pid")) as f:
            return int(f.read())

    def test_com_tela_nao_sobe_xvfb(self):
        _fake_xvfb(self.tmp)
        self._com(display=":1", path=self.tmp)
        with df._tela_virtual() as d:
            self.assertIsNone(d)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "pid")), "não devia ter subido o Xvfb")

    def test_com_wayland_tambem_conta_como_tela(self):
        _fake_xvfb(self.tmp)
        self._com(path=self.tmp)
        os.environ["WAYLAND_DISPLAY"] = "wayland-1"
        with df._tela_virtual() as d:
            self.assertIsNone(d)

    def test_fora_do_linux_nao_mexe(self):
        self._com(path=self.vazia, plataforma="win32")
        with df._tela_virtual() as d:
            self.assertIsNone(d)

    def test_sem_tela_sobe_xvfb_e_encerra_ao_sair(self):
        _fake_xvfb(self.tmp, "97")
        self._com(path=self.tmp)
        with df._tela_virtual() as d:
            self.assertEqual(d, ":97")
            pid = self._pid()
            os.kill(pid, 0)  # está vivo enquanto a tela é usada
        for _ in range(40):
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                break
        else:
            self.fail("o Xvfb ficou rodando depois de sair")

    def test_sem_tela_e_sem_xvfb_diz_o_que_fazer(self):
        self._com(path=self.vazia)
        with self.assertRaises(df.SemTela) as e:
            with df._tela_virtual():
                pass
        self.assertIn("apt install xvfb", str(e.exception))

    def test_xvfb_que_nao_fica_pronto(self):
        _fake_xvfb(self.tmp, saida="", dormir=30)
        self._com(path=self.tmp)
        with mock.patch.object(df, "ESPERA_XVFB_S", 0.4):
            with self.assertRaises(df.SemTela) as e:
                with df._tela_virtual():
                    pass
        self.assertIn("não ficou pronto", str(e.exception))
        pid = self._pid()
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)  # nem deixa processo órfão


class TestesAviso(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bloqueio = os.path.join(self.tmp, "bloqueio.json")
        self.execs = os.path.join(self.tmp, "execucoes.jsonl")
        for cm in (mock.patch.object(estado_fontes, "ARQUIVO_BLOQUEIO", self.bloqueio),
                   mock.patch.object(execucoes, "CAMINHO", self.execs)):
            cm.start()
            self.addCleanup(cm.stop)

    def _bloquear(self, desde_h=-2, ate_h=4):
        f = "%Y-%m-%d %H:%M"
        agora = datetime.now()
        with open(self.bloqueio, "w") as fh:
            json.dump({"desde": (agora + timedelta(hours=desde_h)).strftime(f), "seguidos": 1,
                       "proxima": (agora + timedelta(hours=ate_h)).strftime(f)}, fh)

    def _exec(self, site, estado, motivo=None):
        with open(self.execs, "a", encoding="utf-8") as f:
            f.write(json.dumps({"site": site, "modo": "aluguel", "estado": estado, **({"motivo": motivo} if motivo else {})}) + "\n")

    def test_tudo_certo_sem_aviso(self):
        self.assertIsNone(estado_fontes.aviso_dfimoveis())
        self._exec("DF Imóveis", "concluida")
        self.assertIsNone(estado_fontes.aviso_dfimoveis())

    def test_bloqueio_ativo(self):
        self._bloquear()
        a = estado_fontes.aviso_dfimoveis()
        self.assertIn("anti-robô", a["texto"])
        self.assertIn("não a contorna", a["texto"])
        self.assertEqual(a["link"], "/dfimoveis_receber.html")

    def test_bloqueio_vencido_nao_avisa(self):
        self._bloquear(desde_h=-30, ate_h=-6)
        self.assertIsNone(estado_fontes.aviso_dfimoveis())

    def test_busca_incompleta_diz_o_motivo(self):
        self._exec("DF Imóveis", "incompleta", "sem_tela")
        self.assertIn("xvfb", estado_fontes.aviso_dfimoveis()["texto"].lower())
        self._exec("DF Imóveis", "incompleta", "navegador")
        self.assertIn("não abriu", estado_fontes.aviso_dfimoveis()["texto"])
        self._exec("DF Imóveis", "incompleta")
        self.assertIn("incompleta", estado_fontes.aviso_dfimoveis()["texto"])

    def test_vale_a_ultima_execucao_e_so_do_df_imoveis(self):
        self._exec("DF Imóveis", "incompleta", "sem_tela")
        self._exec("DF Imóveis", "concluida")
        self.assertIsNone(estado_fontes.aviso_dfimoveis(), "a última foi boa")
        self._exec("OLX", "falha")
        self.assertIsNone(estado_fontes.aviso_dfimoveis(), "falha de outro portal não é do DF Imóveis")

    def test_banner_aparece_na_pagina_so_quando_precisa(self):
        csv_ = os.path.join(self.tmp, "a.csv")
        linha = {"id": "1", "site": "X", "titulo": "Casa", "preco": "R$ 3.000", "preco_num": "3000", "cidade": "Gama",
                 "localizacao": "Gama", "quartos": "3", "link": "https://exemplo/1", "excluido": "", "detalhe_ok": "1",
                 "encontrado_em": "2026-11-10 10:00", "vezes_ausente": "0", "imagens": ""}
        store.salvar_todos(csv_, [linha])

        def gerar():
            html_ = os.path.join(self.tmp, "p.html")
            with contextlib.redirect_stdout(io.StringIO()):
                gerar_pagina.gerar(caminho_csv=csv_, caminho_html=html_)
            return open(html_, encoding="utf-8").read()

        self.assertNotIn('class="aviso-fonte"', gerar())
        self._bloquear()
        pagina = gerar()
        self.assertIn('class="aviso-fonte"', pagina)
        self.assertIn('href="/dfimoveis_receber.html"', pagina)
        self.assertIn("anti-robô", pagina)


if __name__ == "__main__":
    unittest.main(verbosity=2)
