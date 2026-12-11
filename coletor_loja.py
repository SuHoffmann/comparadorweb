import json
import re
import shutil
import threading
import time
from urllib.parse import urljoin, urlparse, parse_qsl, urlencode, urlunparse

import requests
from bs4 import BeautifulSoup

CABECALHOS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}
MAX_PAGINAS = 30

# Reaproveita a conexão com o site entre uma página e outra (mais rápido)
SESSAO = requests.Session()
SESSAO.headers.update(CABECALHOS)
RE_ANO = re.compile(r"\b(?:19|20)\d{2}\b")
RE_ANO_PAR = re.compile(r"\b(?:19|20)\d{2}\s*/\s*((?:19|20)\d{2})\b")
# Ano com 2 dígitos, tipo "17/18" (usado por alguns sites, ex.: Biguaçu Veículos)
RE_ANO_CURTO = re.compile(r"(?<![\d/.,])(\d{2})\s*/\s*(\d{2})(?![\d/.,])")
# Ano no fim do link do carro, ex.: .../nissan-march-s-1-0-12v-flex-5p-2018
RE_ANO_URL = re.compile(r"[-_/]((?:19|20)\d{2})/?$")


def ano_curto(texto):
    """Converte '17/18' em '2018' (fica com o ano modelo, o segundo número)."""
    for m in RE_ANO_CURTO.finditer(texto or ""):
        fab, mod = int(m.group(1)), int(m.group(2))
        if not (0 <= mod - fab <= 1 or (fab == 99 and mod == 0)):
            continue   # não parece ano fabricação/modelo (ex.: datas, parcelas)
        limite = (time.localtime().tm_year % 100) + 1
        return str(2000 + mod if mod <= limite else 1900 + mod)
    return ""


def tem_ano(texto):
    return bool(RE_ANO.search(texto) or ano_curto(texto))

# ---------------------------------------------------------------
# ENDEREÇOS DE DADOS (para lojas que carregam por JavaScript, como a Madri)
# Rode "python coletor_loja.py" no seu computador com o link da loja e copie a
# linha "FONTE JSON" que aparecer. Cole aqui dentro das chaves, assim:
#   "madriautomoveis.com.br": {"metodo": "GET", "url": "https://...", "dados": None},
# Com isso o servidor lê a loja direto, sem precisar abrir um navegador.
# ---------------------------------------------------------------
ENDPOINTS_JSON = {
}

# O app define esta função para instalar o navegador só quando for preciso
PREPARAR_NAVEGADOR = None

# ---------------------------------------------------------------
# Registro (log) e status da leitura - separados por usuário/sessão
# ---------------------------------------------------------------
_estado = threading.local()


def _est():
    if not hasattr(_estado, "log"):
        _estado.log = []
        _estado.status = {"incompleto": False, "motivo": ""}
    return _estado


def reiniciar_estado():
    e = _est()
    e.log = []
    e.status = {"incompleto": False, "motivo": ""}


def registrar(msg):
    print(msg)
    _est().log.append(str(msg))


def obter_log():
    return list(_est().log)


def obter_status():
    return dict(_est().status)


def marcar_incompleto(motivo):
    _est().status = {"incompleto": True, "motivo": motivo}
    registrar("AVISO: leitura possivelmente incompleta - " + motivo)


RE_BLOQUEIO = re.compile(
    r"just a moment|cf-chl|cf-browser-verification|captcha|access denied|"
    r"acesso negado|attention required|enable javascript and cookies|"
    r"verifying you are human|are you a robot", re.I)


def parece_bloqueio(html):
    return bool(RE_BLOQUEIO.search(html or "")) and len(html or "") < 60000


MARCAS = ["Chevrolet", "GM", "Volkswagen", "VW", "Fiat", "Ford", "Honda",
          "Hyundai", "Toyota", "Renault", "Jeep", "Nissan", "Peugeot",
          "Citroen", "Citroën", "BMW", "Audi", "Mercedes-Benz", "Mercedes",
          "Mitsubishi", "Kia", "Volvo", "Land Rover", "Suzuki", "Kawasaki",
          "Yamaha", "Chrysler", "Dodge", "Ssangyong", "Mini", "JAC", "Chery",
          "BYD", "Ram", "Porsche", "Lexus", "Subaru", "Troller"]
RE_MARCA = re.compile(
    r"(?<!\w)(" + "|".join(sorted(MARCAS, key=len, reverse=True)) + r")(?!\w)",
    re.I)

CORES = ["Branco", "Branca", "Preto", "Preta", "Prata", "Prateado", "Prateada",
         "Cinza", "Vermelho", "Vermelha", "Azul", "Verde", "Amarelo", "Amarela",
         "Laranja", "Marrom", "Bege", "Dourado", "Dourada", "Vinho", "Grafite",
         "Bordô", "Roxo", "Rosa", "Champagne", "Chumbo"]
RE_COR = re.compile(
    r"(?<![A-Za-zÀ-ÿ])(" + "|".join(sorted(CORES, key=len, reverse=True)) + r")(?![A-Za-zÀ-ÿ])",
    re.I)

RE_CLASSE_MODELO = re.compile(r"model", re.I)
RE_CLASSE_ANO = re.compile(r"year|(?<![a-z])ano(?![a-z])", re.I)
RE_CLASSE_COR = re.compile(r"(?<![a-z])(cor|color|colour)(?![a-z])", re.I)
RE_PRECO = re.compile(r"R\$\s*([\d.]+(?:,\d{2})?)")


def formatar_preco(v):
    s = str(v).strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        n = float(s)
    except ValueError:
        return ""
    if n <= 0:
        return ""
    return "R$ " + f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def achar_cor(card, texto):
    """Procura a cor: primeiro nos blocos marcados como 'cor', depois no texto todo."""
    for el in card.find_all(class_=RE_CLASSE_COR):
        m = RE_COR.search(el.get_text(" ", strip=True))
        if m:
            return m.group(1).capitalize()
    m = RE_COR.search(texto)
    return m.group(1).capitalize() if m else ""


# ---------------------------------------------------------------
# Leitura pelos links/cards do HTML
# ---------------------------------------------------------------
def url_limpa(href, base):
    if not href or href.startswith(("#", "javascript:", "tel:", "mailto:")):
        return None
    u = urlparse(urljoin(base, href))
    if u.netloc != urlparse(base).netloc:
        return None
    return f"{u.scheme}://{u.netloc}{u.path}"


def chave(url):
    partes = [p for p in urlparse(url).path.strip("/").split("/") if p]
    return (partes[0] if len(partes) >= 2 else "", len(partes))


def achar_card(link, k, base):
    alvo = url_limpa(link["href"], base)
    card = link
    while card.parent is not None and card.parent.name not in ("body", "html"):
        vizinhos = set()
        for a in card.parent.find_all("a", href=True):
            u = url_limpa(a["href"], base)
            if u and chave(u) == k:
                vizinhos.add(u)
        if vizinhos != {alvo}:
            break
        card = card.parent
    return card


def extrair_veiculos(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    por_chave = {}
    for a in soup.find_all("a", href=True):
        u = url_limpa(a["href"], base_url)
        if u:
            por_chave.setdefault(chave(u), {}).setdefault(u, a)

    melhores = []
    for k, urls in por_chave.items():
        if len(urls) < 2:
            continue
        achados = []
        for u, a in urls.items():
            card = achar_card(a, k, base_url)
            texto = card.get_text(" ", strip=True)
            if tem_ano(texto) and ("R$" in texto or "km" in texto.lower()):
                achados.append((u, a, card))
        if len(achados) > len(melhores):
            melhores = achados

    veiculos = {}
    for u, a, card in melhores:
        texto = card.get_text(" ", strip=True)
        cab = card.find(["h1", "h2", "h3", "h4"])
        img = card.find("img", alt=True)
        titulo = ((cab.get_text(" ", strip=True) if cab else "")
                  or a.get("title", "") or a.get_text(" ", strip=True)
                  or (img["alt"] if img else "")).strip()

        # alguns sites separam a marca (título) do modelo (outro bloco)
        el_modelo = card.find(class_=RE_CLASSE_MODELO)
        if el_modelo:
            texto_modelo = el_modelo.get_text(" ", strip=True)
            if texto_modelo and texto_modelo.lower() not in titulo.lower():
                titulo = f"{titulo} {texto_modelo}".strip()

        # ano: prefere o bloco marcado como "ano"
        ano = ""
        el_ano = card.find(class_=RE_CLASSE_ANO)
        if el_ano:
            t_ano = el_ano.get_text(" ", strip=True)
            m = RE_ANO.search(t_ano)
            ano = m.group(0) if m else ano_curto(t_ano)
        if not ano:
            m = RE_ANO_PAR.search(texto)
            ano = m.group(1) if m else (RE_ANO.search(texto) or [""])[0]
        if not ano:
            ano = ano_curto(texto)
        if not ano:
            m = RE_ANO_URL.search(u)
            ano = m.group(1) if m else ""

        # o título veio só com a marca? completa com o nome que está no link
        # (ex.: .../veiculo/1244925/nissan-march-s-1-0-12v-flex-5p-2018)
        if not re.sub(r"[\W_]+", "", RE_MARCA.sub("", titulo)):
            slug = urlparse(u).path.rstrip("/").split("/")[-1]
            slug = RE_ANO_URL.sub("", "/" + slug).lstrip("/")
            slug = re.sub(r"(?<![\d.])(\d)-(\d)(?!\d)", r"\1.\2", slug).replace("-", " ").replace("_", " ")
            if len(slug.split()) >= 2:
                titulo = slug.upper()

        mm = RE_MARCA.search(titulo) or RE_MARCA.search(texto)
        km = re.search(r"([\d.]+)\s*km", texto, re.I)
        mp = RE_PRECO.search(texto)
        preco = f"R$ {mp.group(1)}" if mp else ""
        veiculos[u] = {
            "marca": mm.group(1) if mm else "",
            "titulo": titulo,
            "ano": ano,
            "km": km.group(1) if km else "",
            "cor": achar_cor(card, texto),
            "preco": preco,
            "link": u,
            "card_html": str(card)[:4000],
        }
    return veiculos


# ---------------------------------------------------------------
# Leitura por dados JSON (sites que carregam por JavaScript)
# ---------------------------------------------------------------
CHAVES_MODELO = {"modelo", "veiculo", "model", "nome", "titulo", "title"}
CHAVES_ANO = {"ano", "year", "ano_modelo", "anomodelo"}


def parece_veiculo(d):
    chaves = {str(k).lower() for k in d}
    return bool(chaves & CHAVES_MODELO) and bool(chaves & CHAVES_ANO)


def achar_lista_json(obj, nivel=0):
    """Procura a maior lista de itens com cara de veículo dentro de um JSON."""
    melhor = []
    if nivel > 6:
        return melhor
    if isinstance(obj, list):
        amostra = obj[:5]
        if (len(obj) >= 2 and all(isinstance(x, dict) for x in amostra)
                and all(parece_veiculo(x) for x in amostra)):
            melhor = obj
        for x in obj[:20]:
            if isinstance(x, (list, dict)):
                sub = achar_lista_json(x, nivel + 1)
                if len(sub) > len(melhor):
                    melhor = sub
    elif isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, (list, dict)):
                sub = achar_lista_json(v, nivel + 1)
                if len(sub) > len(melhor):
                    melhor = sub
    return melhor


def pegar(item, nomes):
    baixo = {str(k).lower(): v for k, v in item.items()}
    for n in nomes:
        v = baixo.get(n)
        if v not in (None, "") and not isinstance(v, (list, dict)):
            return str(v).strip()
    return ""


def veiculos_do_json(lista):
    saida = {}
    for i, it in enumerate(lista):
        if not isinstance(it, dict):
            continue
        cod = pegar(it, ["cod_veiculo", "id", "codigo"]) or str(i)
        titulo = pegar(it, ["veiculo", "modelo", "model", "nome", "titulo", "title"])
        versao = pegar(it, ["versao", "version", "versão", "descricao_curta"])
        if versao and versao.lower() not in titulo.lower():
            titulo = f"{titulo} {versao}".strip()
        saida[cod] = {
            "marca": pegar(it, ["marca", "brand", "make"]),
            "titulo": titulo,
            "ano": pegar(it, ["ano", "year", "ano_modelo", "anomodelo"]),
            "km": pegar(it, ["km", "quilometragem", "kilometragem", "mileage"]),
            "cor": pegar(it, ["cor", "color", "colour", "cor_veiculo", "corveiculo"]),
            "preco": (formatar_preco(pegar(it, ["valor_oferta"]))
                      or formatar_preco(pegar(it, ["valor", "preco", "price"]))),
            "link": cod,
            "card_html": "",
        }
    return saida


def filtrar_ativos(lista):
    """Tira vendidos/inativos/ocultos, quando o JSON tem esses campos."""
    saida = []
    for it in lista:
        baixo = {str(k).lower(): v for k, v in it.items()}
        ruim = False
        for k in ("vendido", "sold", "oculto", "arquivado", "excluido", "deleted"):
            if baixo.get(k) in (True, 1, "true", "True", "1", "sim", "Sim"):
                ruim = True
        for k in ("ativo", "disponivel", "publicado", "visivel", "active", "published"):
            if k in baixo and baixo[k] in (False, 0, "false", "False", "0", "nao", "não", None):
                ruim = True
        st = str(baixo.get("status", "")).strip().lower()
        if st in ("vendido", "inativo", "oculto", "arquivado", "sold", "inactive", "rascunho", "draft"):
            ruim = True
        if not ruim:
            saida.append(it)
    return saida


def ler_endpoint(info):
    """Lê a lista de veículos direto do endereço de dados (sem navegador)."""
    cab = dict(CABECALHOS)
    cab["Accept"] = "application/json, text/plain, */*"
    metodo = (info.get("metodo") or "GET").upper()
    dados = info.get("dados")
    if metodo == "POST":
        try:
            corpo = json.loads(dados) if dados else None
        except (TypeError, ValueError):
            corpo = None
        if corpo is not None:
            resp = requests.post(info["url"], json=corpo, headers=cab, timeout=30)
        else:
            resp = requests.post(info["url"], data=dados, headers=cab, timeout=30)
    else:
        resp = requests.get(info["url"], headers=cab, timeout=30)
    resp.raise_for_status()
    return achar_lista_json(resp.json())


# ---------------------------------------------------------------
# Paginação e download
# ---------------------------------------------------------------
def descobrir_paginacao(html):
    for href in re.findall(r'href=["\']([^"\']+)["\']', html):
        m = re.search(r"[?&;](page|pagina|pg|paged|p)=\d+", href)
        if m:
            return ("query", m.group(1))
        m = re.search(r"/(page|pagina|pg)/\d+", href)
        if m:
            return ("path", m.group(1))
    return ("query", "page")


def url_da_pagina(url, pagina, estilo):
    tipo, nome = estilo
    if tipo == "path":
        return url.rstrip("/") + f"/{nome}/{pagina}"
    partes = urlparse(url)
    q = dict(parse_qsl(partes.query))
    q[nome] = pagina
    return urlunparse(partes._replace(query=urlencode(q)))


RE_TOTAL = [
    re.compile(r"\bde\s+(\d[\d.]*)\s+ve[ií]culos", re.I),
    re.compile(r"(\d[\d.]*)\s+ve[ií]culos\s+encontrados", re.I),
    re.compile(r"total\s*(?:de)?\s*:?\s*(\d[\d.]*)\s+ve[ií]culos", re.I),
    re.compile(r"\bde\s+(\d[\d.]*)\s+(?:resultados|ofertas|an[uú]ncios|carros)", re.I),
    re.compile(r"(\d[\d.]*)\s+(?:resultados|carros|ofertas|an[uú]ncios)\s+encontrad", re.I),
]


def total_esperado(html):
    """Procura no texto da página o total de veículos (ex.: '1-12 de 36 veículos')."""
    try:
        texto = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    except Exception:
        return None
    for rx in RE_TOTAL:
        m = rx.search(texto)
        if m:
            n = int(m.group(1).replace(".", ""))
            if 1 <= n <= 5000:
                return n
    return None


ESTILOS_ALTERNATIVOS = [("query", "page"), ("query", "pagina"), ("query", "pg"),
                        ("query", "p"), ("query", "paged"),
                        ("path", "page"), ("path", "pagina")]


def achar_estilo_paginacao(url, ja, estilo_atual):
    """Testa outros jeitos de pedir a página 2 até achar um que traga veículos novos."""
    for est in [e for e in ESTILOS_ALTERNATIVOS if e != estilo_atual]:
        alvo2 = url_da_pagina(url, 2, est)
        try:
            achados = extrair_veiculos(baixar_html(alvo2, tentativas=1), alvo2)
        except Exception:
            continue
        if any(k not in ja for k in achados):
            return est
    return None


def baixar_html(alvo, tentativas=3):
    """Baixa a página; tenta de novo se o servidor estiver instável."""
    ultimo = ""
    for t in range(tentativas):
        try:
            resp = SESSAO.get(alvo, timeout=30)
            if resp.status_code in (401, 403):
                ultimo = f"HTTP {resp.status_code} (acesso recusado pelo site)"
                break
            if resp.status_code in (429, 500, 502, 503, 504):
                ultimo = f"HTTP {resp.status_code}"
                if t < tentativas - 1:
                    time.sleep(2 * (t + 1))
                continue
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            ultimo = str(e)
            if t < tentativas - 1:
                time.sleep(2 * (t + 1))
    raise RuntimeError(f"não consegui abrir {alvo}: {ultimo}")


RE_PROXIMO = re.compile(r"pr[oó]xim|carregar mais|ver mais|mostrar mais|mais ve[ií]culos|next|›|»", re.I)


class Navegador:
    """Abre a página num navegador invisível (para sites que carregam por JavaScript)."""

    def __init__(self):
        self.p = None
        self.nav = None
        self.jsons = []   # lista de (dados_json, {"metodo", "url", "dados"})

    def _guardar(self, resp):
        try:
            if "json" in resp.headers.get("content-type", ""):
                req = resp.request
                self.jsons.append((json.loads(resp.text()),
                                   {"metodo": req.method, "url": resp.url,
                                    "dados": req.post_data}))
        except Exception:
            pass

    def _abrir(self):
        if self.nav is not None:
            return
        from playwright.sync_api import sync_playwright
        self.p = sync_playwright().start()
        args = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]

        # RÁPIDO: usa o Chromium que já vem instalado no servidor (linha "chromium"
        # no packages.txt). Assim não precisa baixar o navegador toda vez que o app acorda.
        sistema = shutil.which("chromium") or shutil.which("chromium-browser")
        if sistema:
            try:
                self.nav = self.p.chromium.launch(headless=True, executable_path=sistema, args=args)
                registrar("Usando o navegador já instalado no servidor.")
                return
            except Exception as e:
                registrar(f"Navegador do servidor não abriu ({e}); baixando o do Playwright...")

        # LENTO (plano B): baixa o Chromium do Playwright
        if PREPARAR_NAVEGADOR:
            PREPARAR_NAVEGADOR()
        self.nav = self.p.chromium.launch(headless=True, args=args)

    def _rolar_ate_o_fim(self, pagina, max_voltas=12):
        """Rola aos poucos, como uma pessoa, até a página parar de crescer
        (sites que carregam mais carros conforme você desce)."""
        anterior, iguais = None, 0
        try:
            pagina.mouse.move(640, 450)
        except Exception:
            pass
        for _ in range(max_voltas):
            try:
                for _ in range(4):
                    pagina.mouse.wheel(0, 900)
                    pagina.wait_for_timeout(150)
                pagina.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                pagina.wait_for_timeout(900)
                estado = tuple(pagina.evaluate(
                    "[document.body.scrollHeight, document.querySelectorAll('a[href]').length]"))
            except Exception:
                break
            iguais = iguais + 1 if estado == anterior else 0
            anterior = estado
            if iguais >= 4:
                break

    def _clicar_proximo(self, pagina, numero_proximo):
        """Clica em 'próxima', 'carregar mais' ou no número da próxima página."""
        locais = [
            pagina.get_by_role("button", name=RE_PROXIMO),
            pagina.get_by_role("link", name=RE_PROXIMO),
            pagina.locator("[aria-label*='róxim' i], [aria-label*='next' i], [rel='next']"),
        ]
        for role in ("button", "link"):
            locais.append(pagina.get_by_role(role, name=str(numero_proximo), exact=True))
        for loc in locais:
            try:
                if loc.count() > 0:
                    el = loc.first
                    if el.is_visible() and el.is_enabled():
                        el.click(timeout=5000)
                        return True
            except Exception:
                continue
        return False

    def coletar_paginando(self, alvo, total, extrair, max_passos=120):
        """Abre a página e vai rolando aos poucos (e clicando em 'próxima'/'carregar mais'
        quando travar), juntando os veículos que aparecem a cada passo. Juntar a cada
        passo evita perder carros em sites que apagam os de cima ao carregar novos."""
        self._abrir()
        self.jsons = []
        pagina = self.nav.new_page(viewport={"width": 1280, "height": 900})
        pagina.on("response", self._guardar)
        acumulado = {}
        try:
            pagina.goto(alvo, wait_until="domcontentloaded", timeout=60000)
            try:
                pagina.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            try:
                pagina.mouse.move(640, 450)
            except Exception:
                pass
            sem_novos, cliques, passos = 0, 0, 0
            for passo in range(1, max_passos + 1):
                passos = passo
                novos = {k: v for k, v in extrair(pagina.content(), alvo).items()
                         if k not in acumulado}
                acumulado.update(novos)
                if novos:
                    registrar(f"Navegador, passo {passo}: +{len(novos)} "
                              f"(total lido {len(acumulado)})")
                    sem_novos = 0
                else:
                    sem_novos += 1
                if total and len(acumulado) >= total:
                    break
                if sem_novos >= 4:                       # travou: tenta botão
                    if cliques < 30 and self._clicar_proximo(pagina, cliques + 2):
                        cliques += 1
                        sem_novos = 0
                    elif sem_novos >= 8:
                        break
                try:
                    pagina.mouse.wheel(0, 900)
                    if sem_novos >= 2:
                        pagina.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    pagina.wait_for_timeout(800)
                    if sem_novos == 0 or sem_novos == 3:
                        try:
                            pagina.wait_for_load_state("networkidle", timeout=4000)
                        except Exception:
                            pass
                except Exception:
                    break
            registrar(f"Navegador: {len(acumulado)} veículos em {passos} passos "
                      f"({cliques} cliques em botões).")
            if not (total and len(acumulado) >= total):  # ajuda a entender a paginação do site
                try:
                    textos = [t.strip() for t in pagina.locator(
                        "button, a[role=button]").all_inner_texts() if t.strip()]
                    registrar("Botões visíveis na página: " + " | ".join(textos[:15]))
                except Exception:
                    pass
        finally:
            pagina.close()
        for obj, fonte in self.jsons:                # ajuda a achar o endereço de dados
            if len(achar_lista_json(obj)) >= 2:
                registrar("FONTE JSON: " + json.dumps(fonte, ensure_ascii=False))
        return acumulado

    def melhor_lista_json(self):
        """Maior lista de veículos que o site baixou em JSON enquanto a página abria."""
        melhor, fonte = [], None
        for obj, f in self.jsons:
            sub = achar_lista_json(obj)
            if len(sub) > len(melhor):
                melhor, fonte = sub, f
        return melhor, fonte

    def html(self, alvo):
        self._abrir()
        self.jsons = []
        pagina = self.nav.new_page(viewport={"width": 1280, "height": 900})
        pagina.on("response", self._guardar)
        try:
            pagina.goto(alvo, wait_until="domcontentloaded", timeout=60000)
            try:
                pagina.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            self._rolar_ate_o_fim(pagina)    # carrega itens "preguiçosos"
            return pagina.content()
        finally:
            pagina.close()

    def fechar(self):
        try:
            if self.nav:
                self.nav.close()
            if self.p:
                self.p.stop()
        except Exception:
            pass


# ---------------------------------------------------------------
# Função principal
# ---------------------------------------------------------------
def coletar_estoque_loja(url):
    reiniciar_estado()
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    dominio = urlparse(url).netloc.lower()
    if dominio.startswith("www."):
        dominio = dominio[4:]

    # 1) endereço de dados salvo (rápido e sem navegador)
    info = ENDPOINTS_JSON.get(dominio)
    if info:
        try:
            lista = ler_endpoint(info)
            if len(lista) >= 2:
                todos = veiculos_do_json(lista)
                registrar(f"Estoque lido direto do endereço de dados salvo: {len(todos)} veículos")
                return list(todos.values())
            registrar("O endereço de dados salvo não devolveu veículos; tentando o caminho normal...")
        except Exception as e:
            registrar(f"O endereço de dados salvo falhou ({e}); tentando o caminho normal...")

    # 2) leitura normal, página por página
    todos = {}
    estilo = None
    total = None
    usar_navegador = False
    leu_json = False
    navegador = Navegador()
    try:
        for pagina in range(1, MAX_PAGINAS + 1):
            alvo = url if pagina == 1 else url_da_pagina(url, pagina, estilo)
            try:
                html = navegador.html(alvo) if usar_navegador else baixar_html(alvo)
            except Exception as e:
                if pagina == 1:
                    registrar(f"ERRO ao abrir a primeira página: {e}")
                    break
                marcar_incompleto(f"erro ao abrir a página {pagina}: {e}")
                break

            bloqueado = parece_bloqueio(html)
            if bloqueado:
                registrar(f"AVISO: a página {pagina} parece uma tela de verificação anti-robô.")
            da_pagina = extrair_veiculos(html, alvo)

            if pagina == 1 and not da_pagina and not usar_navegador:
                registrar("Nenhum veículo no HTML simples. Tentando com navegador "
                          "(o site deve carregar por JavaScript)...")
                try:
                    usar_navegador = True
                    html = navegador.html(alvo)
                    da_pagina = extrair_veiculos(html, alvo)
                except Exception as e:
                    registrar(f"ERRO: não consegui abrir o navegador neste computador/servidor: {e}")
                    registrar("Instale com: pip install playwright  e  "
                              "python -m playwright install chromium")
                    break

            if pagina == 1:
                try:
                    nome_arq = "debug_" + urlparse(url).netloc.replace(".", "_") + ".html"
                    with open(nome_arq, "w", encoding="utf-8") as f:
                        f.write(html)
                except Exception:
                    pass
                estilo = descobrir_paginacao(html)
                total = total_esperado(html)
                if total:
                    registrar(f"O site informa {total} veículos no total.")

            if usar_navegador:
                melhor, fonte = [], None
                for obj, f in navegador.jsons:
                    sub = achar_lista_json(obj)
                    if len(sub) > len(melhor):
                        melhor, fonte = sub, f
                if len(melhor) >= 2:
                    todos = veiculos_do_json(melhor)
                    leu_json = True
                    registrar(f"Estoque lido direto dos dados do site: {len(todos)} veículos")
                    if fonte:
                        registrar("FONTE JSON: " + json.dumps({dominio: fonte}, ensure_ascii=False))
                    break

            novos = {k: v for k, v in da_pagina.items() if k not in todos}

            # o site diz que tem mais carros, mas a página 2 não trouxe nada novo:
            # testa outros jeitos de paginar (?pagina=2, ?pg=2, /page/2...)
            if (not novos and pagina == 2 and total and len(todos) < total
                    and not usar_navegador):
                est = achar_estilo_paginacao(url, todos, estilo)
                if est:
                    registrar(f"Paginação do site identificada: {est[1]} ({est[0]})")
                    estilo = est
                    alvo = url_da_pagina(url, 2, estilo)
                    da_pagina = extrair_veiculos(baixar_html(alvo), alvo)
                    novos = {k: v for k, v in da_pagina.items() if k not in todos}

            registrar(f"Página {pagina}: {len(da_pagina)} veículos ({len(novos)} novos)")
            if not novos:
                if pagina > 1 and bloqueado:
                    marcar_incompleto(f"a página {pagina} veio como tela de verificação anti-robô")
                break
            todos.update(novos)
            time.sleep(0.5)
        else:
            marcar_incompleto(f"atingiu o limite de {MAX_PAGINAS} páginas")

        # falta carro (o site informa um total maior) ou o site só abre pelo navegador:
        # continua lendo, rolando a página e clicando em "próxima"/"carregar mais"
        if todos and not leu_json and ((total and len(todos) < total) or usar_navegador):
            if total and len(todos) < total:
                registrar(f"Li {len(todos)} de {total} veículos. Continuando com o navegador "
                          "(rolagem / botão 'próxima' / 'carregar mais')...")
            else:
                registrar("Conferindo se há mais veículos além dos primeiros "
                          "(rolagem / botão 'carregar mais')...")
            try:
                extra = navegador.coletar_paginando(url, total, extrair_veiculos)
                lista_json, _fonte = navegador.melhor_lista_json()
                if len(lista_json) > max(len(extra), len(todos)):
                    registrar(f"Os dados do site trazem {len(lista_json)} veículos.")
                    if len(lista_json) > total:      # inclui vendidos/ocultos?
                        ativos = filtrar_ativos(lista_json)
                        if abs(len(ativos) - total) < abs(len(lista_json) - total):
                            registrar(f"Descartei vendidos/inativos: ficaram {len(ativos)}.")
                            lista_json = ativos
                    registrar("Campos de cada veículo: " + ", ".join(map(str, lista_json[0].keys())))
                    todos = veiculos_do_json(lista_json)
                elif len(extra) > len(todos):
                    todos = {**todos, **extra}
            except Exception as e:
                registrar(f"ERRO ao paginar com o navegador: {e}")
        if total and len(todos) < total and not obter_status()["incompleto"]:
            marcar_incompleto(f"o site informa {total} veículos, mas só consegui ler {len(todos)}")
    finally:
        navegador.fechar()

    if not todos:
        registrar("Não consegui reconhecer os veículos neste site.")
    return list(todos.values())


if __name__ == "__main__":
    link = input("Link do estoque da loja: ").strip()
    if not link:
        link = "https://jjveiculossc.com.br/estoque"
    lista = coletar_estoque_loja(link)
    print(f"\nTOTAL: {len(lista)} veículos\n")
    for v in lista:
        print(f"- {v['marca']} | {v['titulo']} | {v['ano']} | {v['km']} km | "
              f"{v['cor'] or 'cor ?'} | {v['preco']}")
