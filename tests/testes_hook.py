"""Testes do gancho deploy/hooks/pre-commit: tenta commitar de verdade cada tipo de vazamento
(num repositório temporário, com valores FALSOS) e confere que é barrado, e que o que é
legítimo passa. Rodar: python3 testes_hook.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_FALSO = "7000000001:ZZvalorFalsoSoParaTeste_abcdefghijk"   # não bate com o padrão do Telegram
CHAT_FALSO = "9123456789"
TOKEN_PADRAO_TELEGRAM = "123456789:AAH" + "x" * 33


class TestesHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.git("init", "-q", "-b", "main")
        cls.git("config", "user.name", "Teste")
        cls.git("config", "user.email", "1+teste@users.noreply.github.com")
        os.makedirs(os.path.join(cls.tmp, "deploy", "hooks"))
        shutil.copy(os.path.join(RAIZ, "deploy", "hooks", "pre-commit"), os.path.join(cls.tmp, "deploy", "hooks", "pre-commit"))
        cls.git("config", "core.hooksPath", "deploy/hooks")
        cls.escrever("base.txt", "base\n")
        cls.git("add", "base.txt", "deploy")
        assert cls.git("commit", "-q", "-m", "base").returncode == 0

    def setUp(self):  # o arquivo local com os valores "reais" (falsos aqui); alguns testes o apagam
        self.escrever("notificacoes.json", f'{{"telegram_token": "{TOKEN_FALSO}", "telegram_chat_id": "{CHAT_FALSO}"}}')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def git(cls, *args):
        return subprocess.run(["git", *args], cwd=cls.tmp, capture_output=True, text=True)

    @classmethod
    def escrever(cls, nome, conteudo, binario=False):
        caminho = os.path.join(cls.tmp, nome)
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "wb" if binario else "w", **({} if binario else {"encoding": "utf-8"})) as f:
            f.write(conteudo)

    def tentar(self, nome, conteudo, forcar=False, binario=False):
        """Põe o arquivo no índice e tenta commitar; devolve (commit passou?, saída do gancho)."""
        self.escrever(nome, conteudo, binario)
        self.git("add", *(["-f"] if forcar else []), nome)
        r = self.git("commit", "-q", "-m", "teste")
        if r.returncode == 0:
            self.git("reset", "-q", "--hard", "HEAD~1")  # desfaz o commit de teste
        else:
            self.git("reset", "-q", nome)
        try:
            os.remove(os.path.join(self.tmp, nome))
        except OSError:
            pass
        return r.returncode == 0, r.stdout + r.stderr

    def barrado(self, nome, conteudo, motivo="", **kw):
        passou, saida = self.tentar(nome, conteudo, **kw)
        self.assertFalse(passou, f"{nome} deveria ter sido barrado")
        if motivo:
            self.assertIn(motivo, saida)
        return saida

    def liberado(self, nome, conteudo, **kw):
        passou, saida = self.tentar(nome, conteudo, **kw)
        self.assertTrue(passou, f"{nome} deveria passar: {saida}")

    # --- o que tem que ser barrado
    def test_arquivos_de_dados_e_segredo(self):
        self.barrado("notificacoes.json", "{}", "dados/segredo", forcar=True)
        self.barrado("config.json", "{}", forcar=True)
        self.barrado("anuncios.csv", "a,b\n", forcar=True)
        self.barrado("anuncios_venda.html", "<html>", forcar=True)
        self.barrado("execucoes.jsonl", "{}\n", forcar=True)
        self.barrado("run.log", "x", forcar=True)
        self.barrado(".env", "A=1", forcar=True)
        self.barrado("id_ed25519_github", "x", forcar=True)
        self.barrado(".venv/lib/x.txt", "x", "pasta", forcar=True)
        self.barrado("backups/x.txt", "x", "pasta", forcar=True)
        self.barrado("dados/anuncios.txt", "x", "pasta", forcar=True)
        self.barrado("dados/notificacoes.json", "{}", forcar=True)

    def test_segredos_no_conteudo(self):
        saida = self.barrado("nota.txt", f"token = {TOKEN_PADRAO_TELEGRAM}\n", "token do Telegram")
        self.assertNotIn(TOKEN_PADRAO_TELEGRAM, saida, "o gancho não pode imprimir o segredo inteiro")
        self.barrado("nota.txt", "ghp_" + "a" * 36, "token do GitHub")
        self.barrado("nota.txt", "AKIA" + "A" * 16, "chave da AWS")
        self.barrado("nota.txt", "-----" + "BEGIN OPENSSH PRIVATE KEY" + "-----", "chave privada")  # montado em pedaços: o gancho barraria este arquivo

    def test_valor_real_do_arquivo_local_mesmo_fora_do_padrao(self):
        saida = self.barrado("nota.txt", f"coloquei {TOKEN_FALSO} aqui\n", "valor real de telegram_token")
        self.assertNotIn(TOKEN_FALSO, saida)
        self.barrado("nota.txt", f"meu chat é {CHAT_FALSO}\n", "telegram_chat_id")
        self.barrado("nota.txt", "bot 7000000001 aqui\n", "id do bot")

    def test_identidade_pessoal(self):
        self.barrado("nota.txt", "veja /ho" + "me/fulano2/Documentos/x\n", "caminho pessoal")
        self.barrado("nota.txt", "C:\\Users\\Maria\\Desktop\n", "Windows")
        self.barrado("nota.txt", "fale com alguem" + "@gmail.com\n", "e-mail")
        self.barrado("nota.txt", "servidor em 192.168" + ".0.10\n", "endereço IP")

    def test_grande_e_binario(self):
        self.barrado("grande.txt", "x" * (600 * 1024), "grande")
        self.barrado("coisa.bin", b"\x00\x01\x02" * 100, "binário", binario=True)

    # --- o que tem que passar
    def test_legitimo_passa(self):
        self.liberado("main.py", "# comentário comum\nprint('oi')\n")
        self.liberado("notificacoes.example.json", '{"telegram_token": "", "telegram_chat_id": ""}')
        self.liberado("nota.txt", "autor 1+teste@users.noreply.github.com, git@github.com, noreply@anthropic.com\n")
        self.liberado("nota.txt", "usar /home/usuario/projeto e Chrome/120.0.0.0 e leaflet@1.9.4/dist\n")
        self.liberado("nota.txt", "127.0.0.1 e 0.0.0.0 são locais\n")
        self.liberado("icone.png", b"\x89PNG\x00\x00", binario=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
