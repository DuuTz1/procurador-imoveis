"""Testes do `procurador/qualidade/auditar.py consistencia` sincronizado com a trava dos jobs.

Tudo isolado: CSVs, páginas e a própria trava (.scan.lock) ficam numa pasta
temporária — não lê nem grava os dados de produção, não acessa site nenhum e não
encosta na trava real dos jobs. Uma "busca" é simulada por outro processo que
segura a mesma trava (bloqueio.trava_scan) apontando pro arquivo temporário.

    ./.venv/bin/python -m unittest tests.testes_auditoria -v      # (ou: python tests/testes_auditoria.py)
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:  # permite rodar como script (python tests/x.py) além de -m
    sys.path.insert(0, RAIZ)

from procurador.qualidade import auditar
from procurador.nucleo import bloqueio
from procurador.nucleo import execucoes
from procurador.web import gerar_pagina
from procurador.nucleo import caminhos, store

DIR = RAIZ  # raiz do repositório (é onde os processos filhos importam o pacote)
AUDITAR_ANTIGO = os.path.join(caminhos.pasta_dados(), "backups", "procurador/qualidade/auditar.py.antes-trava")

# Processo que imita uma busca: pega a trava temporária, avisa "TRAVADO", opcionalmente
# grava o CSV (e regenera a página no fim, como procurador/jobs/aluguel.py/main_venda.py), e solta a trava.
SEGURADOR = r"""
import sys, time, json, contextlib, io
sys.path.insert(0, {dir!r})
from procurador.nucleo import bloqueio, store
from procurador.web import gerar_pagina
bloqueio.CAMINHO_LOCK = {lock!r}
cfg = json.loads({cfg!r})
with bloqueio.trava_scan(esperar_seg=0) as ok:
    print("TRAVADO" if ok else "OCUPADO", flush=True)
    if ok:
        if cfg.get("linha_nova"):
            store.salvar_todos(cfg["csv"], store.carregar_todos(cfg["csv"]) + [cfg["linha_nova"]])
        time.sleep(cfg["segura_seg"])
        if cfg.get("regenerar"):
            with contextlib.redirect_stdout(io.StringIO()):
                gerar_pagina.gerar(caminho_csv=cfg["csv"], caminho_html=cfg["html"])
"""


def linha(i, site="X", **extra):
    base = {"id": str(i), "site": site, "titulo": f"Casa {i}", "preco": "R$ 3.000", "preco_num": "3000",
            "localizacao": "Gama", "cidade": "Gama", "area_m2": "100", "quartos": "3", "banheiros": "2",
            "link": f"https://exemplo.invalid/{i}", "imagens": "", "excluido": "", "detalhe_ok": "1",
            "vezes_ausente": "0", "encontrado_em": "2026-10-29 05:00", "condominio": "0",
            "condominio_status": "CONFIRMADO"}
    base.update(extra)
    return base


class BaseAuditoria(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lock = os.path.join(t, ".scan.lock")
        self.csv_alu, self.html_alu = os.path.join(t, "a.csv"), os.path.join(t, "a.html")
        self.csv_ven, self.html_ven = os.path.join(t, "v.csv"), os.path.join(t, "v.html")
        store.salvar_todos(self.csv_alu, [linha(1), linha(2), linha(3, excluido="anúncio removido")])
        store.salvar_todos(self.csv_ven, [linha(10, tipo_imovel="casa"), linha(11, tipo_imovel="lote")])
        self.regenerar()

        self._orig = (bloqueio.CAMINHO_LOCK, auditar.BASES, auditar.INTERVALO_TRAVA_SEG)
        bloqueio.CAMINHO_LOCK = self.lock
        auditar.BASES = {"aluguel": (self.csv_alu, self.html_alu), "venda": (self.csv_ven, self.html_ven)}
        auditar.INTERVALO_TRAVA_SEG = 0.1
        self.processos = []

        self.jsonl = os.path.join(t, "e.jsonl")
        regs = [{"run_id": f"r{i}", "quando": f"2026-10-2{i}T06:00:00", "modo": "aluguel", "site": "X",
                 "estado": "concluida", "encontrados": 100 - (60 if i == 8 else 0), "novos": 1,
                 "removidos_agora": 0, "ativos_exibidos": 2, "duracao_s": 5} for i in range(4, 9)]
        with open(self.jsonl, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in regs))
        self._carregar = execucoes.carregar
        execucoes.carregar = lambda caminho=self.jsonl: self._carregar(caminho)

    def tearDown(self):
        bloqueio.CAMINHO_LOCK, auditar.BASES, auditar.INTERVALO_TRAVA_SEG = self._orig
        execucoes.carregar = self._carregar
        for p in self.processos:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()
        self.tmp.cleanup()

    def regenerar(self):
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=self.csv_alu, caminho_html=self.html_alu)
            gerar_pagina.gerar(caminho_csv=self.csv_ven, caminho_html=self.html_ven, mostrar_filtro_tipo=True)

    def segurar_trava(self, segura_seg, **cfg):
        """Sobe a "busca" e só volta quando ela já está com a trava."""
        cfg = {"segura_seg": segura_seg, "csv": self.csv_ven, "html": self.html_ven, **cfg}
        codigo = SEGURADOR.format(dir=DIR, lock=self.lock, cfg=json.dumps(cfg))
        p = subprocess.Popen([sys.executable, "-c", codigo], stdout=subprocess.PIPE, text=True)
        self.processos.append(p)
        self.assertEqual(p.stdout.readline().strip(), "TRAVADO")
        return p

    def auditar(self, espera_seg=5.0, bloqueante=True, tudo=False):
        saida = io.StringIO()
        inicio = time.time()
        with contextlib.redirect_stdout(saida):
            codigo = auditar.consistencia_sincronizada(espera_seg, bloqueante=bloqueante, com_execucoes=tudo)
        return codigo, saida.getvalue(), time.time() - inicio

    def trava_ocupada_para_outro_processo(self):
        """True se OUTRO processo não consegue a trava agora (ela está mesmo segura)."""
        codigo = SEGURADOR.format(dir=DIR, lock=self.lock, cfg=json.dumps({"segura_seg": 0}))
        r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, timeout=30)
        return r.stdout.strip() == "OCUPADO"

    def trava_livre(self):
        with bloqueio.trava_scan(esperar_seg=0) as ok:
            return ok


class TestConsistenciaSincronizada(BaseAuditoria):
    def test_sem_job_rodando_confirma_consistencia(self):
        codigo, saida, _ = self.auditar()
        self.assertEqual(codigo, auditar.OK, saida)
        self.assertIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertIn("elegíveis fora do HTML: 0", saida)
        self.assertTrue(self.trava_livre(), "a auditoria deixou a trava presa")

    def test_busca_segurando_trava_nao_bloqueante_nao_compara(self):
        # busca no meio do caminho: CSV já tem anúncio novo, página ainda não
        self.segurar_trava(30, linha_nova=linha(12, tipo_imovel="casa"))
        chamadas = []
        original = auditar.cmd_consistencia
        auditar.cmd_consistencia = lambda: chamadas.append(1) or original()
        try:
            codigo, saida, dur = self.auditar(bloqueante=False)
        finally:
            auditar.cmd_consistencia = original
        self.assertEqual(codigo, auditar.NAO_EXECUTADA, saida)
        self.assertIn("AUDITORIA NÃO EXECUTADA", saida)
        self.assertIn("busca ou job em andamento", saida)
        self.assertNotIn("DIVERGÊNCIA", saida)
        self.assertEqual(chamadas, [], "comparou dados com a busca em andamento")
        self.assertLess(dur, 2, "o modo não bloqueante não deveria esperar")

    def test_busca_libera_antes_do_timeout(self):
        # a busca grava o CSV, demora, regenera a página e solta a trava (como procurador/jobs/venda.py)
        p = self.segurar_trava(1.5, linha_nova=linha(12, tipo_imovel="casa"), regenerar=True)
        codigo, saida, dur = self.auditar(espera_seg=20)
        p.wait(timeout=10)
        self.assertEqual(codigo, auditar.OK, saida)
        self.assertIn("aguardando", saida)
        self.assertIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertIn("HTML: 3 cards", saida, "não leu o estado final da busca")
        self.assertGreaterEqual(dur, 1.0, "deveria ter esperado a busca soltar a trava")
        self.assertTrue(self.trava_livre())

    def test_timeout_sem_liberar_trava(self):
        self.segurar_trava(30, linha_nova=linha(12, tipo_imovel="casa"))
        codigo, saida, dur = self.auditar(espera_seg=0.6)
        self.assertEqual(codigo, auditar.NAO_EXECUTADA, saida)
        self.assertIn("AUDITORIA NÃO EXECUTADA", saida)
        self.assertIn("não foi liberada", saida)
        self.assertNotIn("DIVERGÊNCIA", saida)
        self.assertNotIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertNotIn("elegíveis fora do HTML", saida, "comparou mesmo sem a trava")
        self.assertLess(dur, 5)

    def test_excecao_na_auditoria_libera_trava(self):
        original = auditar.ids_no_html
        def explode(_):
            raise RuntimeError("HTML ilegível (simulado)")
        auditar.ids_no_html = explode
        try:
            codigo, saida, _ = self.auditar()
        finally:
            auditar.ids_no_html = original
        self.assertEqual(codigo, auditar.ERRO, saida)
        self.assertIn("AUDITORIA FALHOU", saida)
        self.assertIn("HTML ilegível", saida)
        self.assertTrue(self.trava_livre(), "exceção deixou a trava presa neste processo")
        p = self.segurar_trava(0)  # e outro processo (uma busca) também consegue pegar
        p.wait(timeout=10)

    def test_divergencia_real_com_trava_obtida(self):
        # anúncio elegível gravado sem regenerar a página, e nenhuma busca rodando
        store.salvar_todos(self.csv_ven, store.carregar_todos(self.csv_ven) + [linha(12, tipo_imovel="casa")])
        codigo, saida, _ = self.auditar()
        self.assertEqual(codigo, auditar.DIVERGENCIA, saida)
        self.assertIn("DIVERGÊNCIA CONFIRMADA", saida)
        self.assertIn("elegíveis fora do HTML: 1", saida)
        self.assertIn("X:12", saida)
        self.assertTrue(self.trava_livre())

    def test_trava_inutilizavel_nao_executa(self):
        bloqueio.CAMINHO_LOCK = os.path.join(self.tmp.name, "pasta-que-nao-existe", ".scan.lock")
        codigo, saida, _ = self.auditar()
        self.assertEqual(codigo, auditar.NAO_EXECUTADA, saida)
        self.assertIn("não consegui usar a trava", saida)
        self.assertNotIn("CONSISTÊNCIA CONFIRMADA", saida)


class TestModoTudo(BaseAuditoria):
    """`tudo` = consistência + histórico de execuções numa única aquisição da trava."""

    def test_sem_job_consistencia_e_historico_sincronizados(self):
        codigo, saida, _ = self.auditar(tudo=True)
        self.assertEqual(codigo, auditar.OK, saida)
        self.assertIn("elegíveis fora do HTML: 0", saida)
        self.assertIn("== X (5 execução(ões) registradas)", saida)
        self.assertIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertNotIn("NÃO SINCRONIZADO", saida)
        self.assertTrue(self.trava_livre())

    def test_uma_unica_aquisicao_e_trava_segura_durante_o_historico(self):
        aquisicoes, ocupada_no_historico = [], []
        trava_original, historico_original = bloqueio.trava_scan, auditar.cmd_execucoes

        def trava_contada(*a, **k):
            aquisicoes.append(k.get("esperar_seg"))
            return trava_original(*a, **k)

        def historico_checando(*a):
            ocupada_no_historico.append(self.trava_ocupada_para_outro_processo())
            return historico_original(*a)

        bloqueio.trava_scan, auditar.cmd_execucoes = trava_contada, historico_checando
        try:
            codigo, saida, dur = self.auditar(espera_seg=60, tudo=True)
        finally:
            bloqueio.trava_scan, auditar.cmd_execucoes = trava_original, historico_original
        self.assertEqual(codigo, auditar.OK, saida)
        self.assertEqual(len(aquisicoes), 1, f"pegou a trava {len(aquisicoes)} vezes")
        self.assertEqual(ocupada_no_historico, [True], "histórico lido fora da trava")
        self.assertLess(dur, 30, "esperou pela própria trava (deadlock até o timeout)")
        self.assertTrue(self.trava_livre())

    def test_busca_em_andamento_nao_bloqueante(self):
        self.segurar_trava(30, linha_nova=linha(12, tipo_imovel="casa"))
        codigo, saida, dur = self.auditar(bloqueante=False, tudo=True)
        self.assertEqual(codigo, auditar.NAO_EXECUTADA, saida)
        self.assertIn("AUDITORIA NÃO EXECUTADA", saida)
        self.assertNotIn("elegíveis fora do HTML", saida, "comparou CSV x HTML com a busca rodando")
        self.assertNotIn("DIVERGÊNCIA", saida)
        self.assertIn("NÃO SINCRONIZADO", saida)
        self.assertIn("== X (5 execução(ões) registradas)", saida)
        self.assertLess(dur, 2)

    def test_busca_termina_durante_a_espera(self):
        p = self.segurar_trava(1.5, linha_nova=linha(12, tipo_imovel="casa"), regenerar=True)
        codigo, saida, dur = self.auditar(espera_seg=20, tudo=True)
        p.wait(timeout=10)
        self.assertEqual(codigo, auditar.OK, saida)
        self.assertIn("aguardando", saida)
        self.assertIn("HTML: 3 cards", saida)
        self.assertNotIn("NÃO SINCRONIZADO", saida)
        self.assertGreaterEqual(dur, 1.0)

    def test_timeout(self):
        self.segurar_trava(30, linha_nova=linha(12, tipo_imovel="casa"))
        codigo, saida, dur = self.auditar(espera_seg=0.6, tudo=True)
        self.assertEqual(codigo, auditar.NAO_EXECUTADA, saida)
        self.assertIn("não foi liberada", saida)
        self.assertNotIn("elegíveis fora do HTML", saida)
        self.assertNotIn("DIVERGÊNCIA", saida)
        self.assertNotIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertIn("NÃO SINCRONIZADO", saida)
        self.assertLess(dur, 5)

    def test_divergencia_real(self):
        store.salvar_todos(self.csv_ven, store.carregar_todos(self.csv_ven) + [linha(12, tipo_imovel="casa")])
        codigo, saida, _ = self.auditar(tudo=True)
        self.assertEqual(codigo, auditar.DIVERGENCIA, saida)
        self.assertIn("DIVERGÊNCIA CONFIRMADA", saida)
        self.assertIn("X:12", saida)
        self.assertIn("== X (5 execução(ões) registradas)", saida)
        self.assertNotIn("NÃO SINCRONIZADO", saida)
        self.assertTrue(self.trava_livre())

    def test_excecao_no_historico_libera_trava(self):
        original = auditar.cmd_execucoes
        def explode(*_):
            raise ValueError("jsonl corrompido (simulado)")
        auditar.cmd_execucoes = explode
        try:
            codigo, saida, _ = self.auditar(tudo=True)
        finally:
            auditar.cmd_execucoes = original
        self.assertEqual(codigo, auditar.ERRO, saida)
        self.assertIn("jsonl corrompido", saida)
        self.assertNotIn("CONSISTÊNCIA CONFIRMADA", saida)
        self.assertTrue(self.trava_livre())

    def test_saida_comeca_igual_a_versao_anterior(self):
        """Com a trava livre, o conteúdo é o do `tudo` antigo + a linha final de status."""
        _, antiga = self.rodar_tudo_antigo()
        codigo, nova, _ = self.auditar(tudo=True)
        self.assertEqual(codigo, auditar.OK)
        self.assertTrue(nova.startswith(antiga), (antiga, nova))
        self.assertEqual(nova[len(antiga):].strip().splitlines(), [
            "CONSISTÊNCIA CONFIRMADA: CSV e página lidos sob a trava dos jobs (estado estável)."])

    def rodar_tudo_antigo(self):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            p = auditar.cmd_consistencia()
            print()
            auditar.cmd_execucoes()
        return p, saida.getvalue()


class TestArgumentos(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.pop("AUDITAR_ESPERA_MIN", None)

    def tearDown(self):
        os.environ.pop("AUDITAR_ESPERA_MIN", None)
        if self._env is not None:
            os.environ["AUDITAR_ESPERA_MIN"] = self._env

    def test_padrao_espera_bloqueante(self):
        self.assertEqual(auditar._args_consistencia([]), (auditar.ESPERA_PADRAO_MIN * 60, True))

    def test_espera_por_argumento_e_por_variavel(self):
        self.assertEqual(auditar._args_consistencia(["--espera-min", "2.5"]), (150, True))
        os.environ["AUDITAR_ESPERA_MIN"] = "1"
        self.assertEqual(auditar._args_consistencia([]), (60, True))
        self.assertEqual(auditar._args_consistencia(["--espera-min", "3"]), (180, True), "argumento vence a variável")

    def test_sem_esperar(self):
        self.assertEqual(auditar._args_consistencia(["--sem-esperar"])[1], False)

    def test_argumento_invalido(self):
        for args in (["--espera-min"], ["--espera-min", "abc"], ["--espera-min", "-1"]):
            self.assertIsNone(auditar._args_consistencia(args), args)

    def test_cli_argumento_invalido_nao_audita(self):
        for modo in ("consistencia", "tudo"):
            r = subprocess.run([sys.executable, "-m", "procurador.qualidade.auditar", modo, "--espera-min", "abc"],
                               capture_output=True, text=True, timeout=60, cwd=RAIZ)
            self.assertEqual(r.returncode, auditar.NAO_EXECUTADA, r.stdout + r.stderr)
            self.assertIn(f"uso: python -m procurador.qualidade.auditar {modo}", r.stdout)
            self.assertNotIn("CSV:", r.stdout)
            self.assertNotIn("execução(ões)", r.stdout)


class TestCompatibilidade(BaseAuditoria):
    """Os outros modos continuam iguais (comparado com o procurador/qualidade/auditar.py de antes da mudança)."""

    def rodar(self, modulo, comando, *args):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            retorno = getattr(modulo, comando)(*args)
        return retorno, saida.getvalue()

    def comandos(self):
        return [("cmd_anuncio", "12"), ("cmd_anuncio", "1"), ("cmd_regiao", "gama"),
                ("cmd_execucoes", None), ("cmd_consistencia",)]

    def test_modos_existentes_funcionam(self):
        _, s = self.rodar(auditar, "cmd_anuncio", "1")
        self.assertIn("ESTÁGIO: EXIBIDO", s)
        _, s = self.rodar(auditar, "cmd_regiao", "gama")
        self.assertIn("registro(s) cujo local contém", s)
        _, s = self.rodar(auditar, "cmd_execucoes", None)
        self.assertIn("ANOMALIA", s)
        problemas, s = self.rodar(auditar, "cmd_consistencia")
        self.assertEqual(problemas, 0, s)  # a comparação crua continua igual (usada pelo modo `tudo`)

    def test_saida_igual_a_versao_anterior(self):
        if not os.path.exists(AUDITAR_ANTIGO):
            self.skipTest(f"sem {AUDITAR_ANTIGO} pra comparar")
        carregador = importlib.machinery.SourceFileLoader("auditar_antigo", AUDITAR_ANTIGO)  # sem extensão .py
        spec = importlib.util.spec_from_file_location("auditar_antigo", AUDITAR_ANTIGO, loader=carregador)
        antigo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(antigo)
        antigo.BASES = auditar.BASES
        # um anúncio elegível fora da página, pra comparar também a saída de divergência
        store.salvar_todos(self.csv_ven, store.carregar_todos(self.csv_ven) + [linha(12, tipo_imovel="casa")])
        for comando, *args in self.comandos():
            with self.subTest(comando=comando, args=args):
                self.assertEqual(self.rodar(antigo, comando, *args), self.rodar(auditar, comando, *args))


if __name__ == "__main__":
    unittest.main(verbosity=2)
