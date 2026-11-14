"""O servidor só pode entregar as páginas públicas: nada de segredo, dado, código ou .git.
Roda numa pasta temporária com arquivos FALSOS. Rodar: python3 testes_servidor.py"""
import http.client
import http.server
import os
import tempfile
import threading
import unittest

import servidor

PUBLICAS = ["anuncios.html", "anuncios_venda.html", "configuracao.html", "configuracao_venda.html",
            "dfimoveis_receber.html", "status_busca.js"]
PRIVADOS = ["notificacoes.json", "anuncios.csv", "anuncios_venda.csv", "config.json", "config_venda.json",
            "servidor.py", "execucoes.jsonl", ".git/config", "dados/anuncios.csv", "backups/x.txt"]


class TestesServidor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        for nome in PUBLICAS + PRIVADOS:
            caminho = os.path.join(cls.tmp, nome)
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            with open(caminho, "w", encoding="utf-8") as f:
                f.write("CONTEUDO-SECRETO-FALSO" if nome in PRIVADOS else "pagina publica")
        cls.original, servidor.DIRETORIO = servidor.DIRETORIO, cls.tmp
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        cls.porta = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        servidor.DIRETORIO = cls.original

    def pedir(self, caminho, metodo="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=5)
        c.request(metodo, caminho)
        r = c.getresponse()
        corpo = r.read().decode("utf-8", "replace")
        c.close()
        return r.status, corpo, r.getheader("Location")

    def test_paginas_publicas_sao_entregues(self):
        for nome in PUBLICAS:
            status, corpo, _ = self.pedir("/" + nome)
            self.assertEqual((status, corpo), (200, "pagina publica"), nome)
            self.assertEqual(self.pedir("/" + nome + "?x=1")[0], 200, nome + " com query")
            self.assertEqual(self.pedir("/" + nome, "HEAD")[0], 200, nome + " HEAD")

    def test_arquivos_privados_dao_404(self):
        for nome in PRIVADOS:
            for metodo in ("GET", "HEAD"):
                status, corpo, _ = self.pedir("/" + nome, metodo)
                self.assertEqual(status, 404, f"{metodo} /{nome}")
                self.assertNotIn("SECRETO", corpo)

    def test_truques_de_caminho(self):
        for caminho in ("/anuncios.html/../notificacoes.json", "/%2e%2e/notificacoes.json", "/./notificacoes.json",
                        "//notificacoes.json", "/%6eotificacoes.json", "/anuncios.html%00.json", "/.git/", "/dados/", "/backups/",
                        "/anuncios.html/", "/Anuncios.html"):
            status, corpo, _ = self.pedir(caminho)
            self.assertNotEqual(status, 200, caminho)
            self.assertNotIn("SECRETO", corpo, caminho)

    def test_raiz_redireciona_e_nao_lista_pasta(self):
        status, corpo, destino = self.pedir("/")
        self.assertEqual((status, destino), (302, "/anuncios.html"))
        self.assertNotIn("notificacoes", corpo)


if __name__ == "__main__":
    unittest.main(verbosity=2)
