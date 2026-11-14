"""Testes de procurador/manutencao/migrar_layout.py (num layout antigo FALSO, em pasta temporária).
Rodar: python -m unittest tests.testes_migracao -v"""
import io
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from procurador.manutencao import migrar_layout
from procurador.nucleo import bloqueio, caminhos


class TestesMigracao(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self.tmp.name) / "repo"
        self.dados = Path(self.tmp.name) / "repo" / "dados"
        self.raiz.mkdir()
        for nome in ("anuncios.csv", "anuncios_venda.csv", "config.json", "notificacoes.json", "run3.log", "codigo.py"):
            (self.raiz / nome).write_text(nome, encoding="utf-8")
        (self.raiz / "backups").mkdir()
        (self.raiz / "backups" / "b.csv").write_text("b", encoding="utf-8")
        (self.raiz / ".scan.lock").write_text("", encoding="utf-8")
        self._orig = (caminhos.RAIZ, os.environ.get("PROCURADOR_DADOS"))
        caminhos.RAIZ = self.raiz
        os.environ["PROCURADOR_DADOS"] = str(self.dados)

    def tearDown(self):
        caminhos.RAIZ = self._orig[0]
        if self._orig[1] is None:
            os.environ.pop("PROCURADOR_DADOS", None)
        else:
            os.environ["PROCURADOR_DADOS"] = self._orig[1]
        self.tmp.cleanup()

    def rodar(self, *args):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            codigo = migrar_layout.main(list(args))
        return codigo, saida.getvalue()

    def test_simular_nao_move_nada(self):
        codigo, saida = self.rodar("--simular")
        self.assertEqual(codigo, 0)
        self.assertIn("[simulação]", saida)
        self.assertTrue((self.raiz / "anuncios.csv").exists())
        self.assertFalse((self.dados / "anuncios.csv").exists())

    def test_move_dados_e_deixa_o_codigo(self):
        codigo, _ = self.rodar()
        self.assertEqual(codigo, 0)
        for nome in ("anuncios.csv", "anuncios_venda.csv", "config.json", "notificacoes.json", "run3.log"):
            self.assertTrue((self.dados / nome).exists(), nome)
            self.assertFalse((self.raiz / nome).exists(), nome)
        self.assertEqual((self.dados / "anuncios.csv").read_text(encoding="utf-8"), "anuncios.csv")
        self.assertTrue((self.dados / "backups" / "b.csv").exists())
        self.assertTrue((self.raiz / "codigo.py").exists(), "arquivo que não é dado não pode ser movido")
        self.assertFalse((self.raiz / ".scan.lock").exists(), "a trava antiga sem uso é removida")

    def test_idempotente(self):
        self.rodar()
        codigo, saida = self.rodar()
        self.assertEqual(codigo, 0)
        self.assertIn("Nada a migrar", saida)
        self.assertEqual((self.dados / "anuncios.csv").read_text(encoding="utf-8"), "anuncios.csv")

    def test_conflito_nao_sobrescreve(self):
        self.dados.mkdir()
        (self.dados / "anuncios.csv").write_text("NOVO", encoding="utf-8")
        codigo, saida = self.rodar()
        self.assertEqual(codigo, 2)
        self.assertIn("AVISO", saida)
        self.assertEqual((self.dados / "anuncios.csv").read_text(encoding="utf-8"), "NOVO")
        self.assertEqual((self.raiz / "anuncios.csv").read_text(encoding="utf-8"), "anuncios.csv")
        self.assertTrue((self.dados / "config.json").exists(), "o resto migra normalmente")

    def test_aborta_com_busca_em_andamento(self):
        with bloqueio._trava(str(self.raiz / ".scan.lock"), 0, 1) as obtida:
            self.assertTrue(obtida)
            # outro "processo": uma segunda trava no mesmo arquivo falha, como em produção
            import subprocess
            r = subprocess.run([sys.executable, "-c",
                                "import sys; sys.path.insert(0, %r); from procurador.manutencao import migrar_layout as m; "
                                "from procurador.nucleo import caminhos; from pathlib import Path; caminhos.RAIZ = Path(%r); sys.exit(m.main([]))"
                                % (RAIZ, str(self.raiz))], capture_output=True, text=True,
                               env={**os.environ, "PROCURADOR_DADOS": str(self.dados)})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("busca em andamento", r.stdout)
        self.assertTrue((self.raiz / "anuncios.csv").exists(), "nada pode ter sido movido")


if __name__ == "__main__":
    unittest.main(verbosity=2)
