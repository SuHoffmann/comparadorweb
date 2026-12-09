"""Abre o app do Streamlit e, se ele estiver dormindo, clica no botão para acordar.
Quem roda este arquivo é o GitHub (veja .github/workflows/manter_acordado.yml),
não precisa rodar no seu computador."""
import os
import re

from playwright.sync_api import sync_playwright

URL = os.environ["APP_URL"]

with sync_playwright() as p:
    nav = p.chromium.launch(headless=True)
    pagina = nav.new_page()
    pagina.goto(URL, wait_until="domcontentloaded", timeout=90000)
    pagina.wait_for_timeout(10000)

    botao = pagina.get_by_role("button", name=re.compile(r"get this app back up", re.I))
    if botao.count() > 0:
        botao.first.click()
        print("O app estava dormindo. Cliquei para acordar.")
        pagina.wait_for_timeout(90000)   # espera ele terminar de ligar
    else:
        print("O app já estava acordado.")
        pagina.wait_for_timeout(15000)   # fica um pouco na página (conta como visita)
    nav.close()
