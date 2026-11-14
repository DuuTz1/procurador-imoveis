"""Os modelos de serviço systemd (deploy/systemd/*.in) só podem mandar rodar módulos e
arquivos que existem. Pegou um erro real da reorganização: o serviço web ainda apontava
para servidor.py na raiz. Rodar: python -m tests.testes_deploy"""
import importlib.util
import os
import re
import sys
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELOS = os.path.join(RAIZ, "deploy", "systemd")


class TestesDeploy(unittest.TestCase):
    def test_todo_exec_start_aponta_para_algo_que_existe(self):
        sys.path.insert(0, RAIZ)
        vistos = 0
        for nome in sorted(os.listdir(MODELOS)):
            if not nome.endswith(".service.in"):
                continue
            with open(os.path.join(MODELOS, nome), encoding="utf-8") as f:
                linhas = [l.strip() for l in f if l.strip().startswith("ExecStart=")]
            self.assertEqual(len(linhas), 1, nome)
            comando = linhas[0].split("=", 1)[1].replace("__DIR__", RAIZ).split()
            if "-m" in comando:
                modulo = comando[comando.index("-m") + 1]
                self.assertIsNotNone(importlib.util.find_spec(modulo), f"{nome}: módulo {modulo} não existe")
            else:
                scripts = [c for c in comando[1:] if c.endswith(".py")]
                self.assertTrue(scripts, f"{nome}: nem -m nem script .py")
                for s in scripts:
                    self.assertTrue(os.path.exists(s), f"{nome}: {s} não existe")
            vistos += 1
        self.assertGreaterEqual(vistos, 5, "esperava ao menos os 5 serviços")

    def test_working_directory_e_a_raiz_do_repositorio(self):
        for nome in os.listdir(MODELOS):
            if nome.endswith(".service.in"):
                with open(os.path.join(MODELOS, nome), encoding="utf-8") as f:
                    self.assertIn("WorkingDirectory=__DIR__", f.read(), nome)  # `python -m procurador...` precisa da raiz

    def test_nenhum_modelo_tem_caminho_pessoal(self):
        for nome in os.listdir(MODELOS):
            with open(os.path.join(MODELOS, nome), encoding="utf-8") as f:
                self.assertIsNone(re.search(r"/home/[a-z0-9_.-]+/", f.read()), nome)


if __name__ == "__main__":
    unittest.main(verbosity=2)
