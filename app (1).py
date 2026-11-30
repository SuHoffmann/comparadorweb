import re
import subprocess
import sys

import streamlit as st

import coletor_loja
from coletor_loja import coletar_estoque_loja
from comparador import comparar, filtrar, nome

st.set_page_config(page_title="Comparador de Estoque", page_icon="🚗", layout="wide")


@st.cache_resource
def instalar_navegador():
    """Baixa o Chromium do Playwright (só roda quando alguma loja precisa de navegador)."""
    try:
        r = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                           capture_output=True, text=True, timeout=900)
        saida = ((r.stdout or "") + (r.stderr or "")).strip()
        return f"código {r.returncode}. " + saida[-500:]
    except Exception as e:
        return f"falhou: {e}"


def preparar_navegador():
    coletor_loja.registrar("Preparando o navegador do servidor (pode demorar na 1ª vez)...")
    coletor_loja.registrar("Instalação do navegador: " + instalar_navegador())


coletor_loja.PREPARAR_NAVEGADOR = preparar_navegador


def ler_km(texto):
    digitos = re.sub(r"\D", "", texto or "")
    return int(digitos) if digitos else None


class _NaoCachear(Exception):
    """Usada para NÃO guardar no cache leituras vazias ou incompletas."""

    def __init__(self, dados):
        super().__init__("não cachear")
        self.dados = dados


@st.cache_data(ttl=600, show_spinner=False)
def _coletar_cache(link):
    lista = coletar_estoque_loja(link)
    dados = (lista, coletor_loja.obter_log(), coletor_loja.obter_status())
    if not lista or dados[2].get("incompleto"):
        raise _NaoCachear(dados)
    return dados


def coletar(link):
    """Devolve (lista de veículos, registro da leitura, status)."""
    try:
        return _coletar_cache(link)
    except _NaoCachear as e:
        return e.dados


def mostrar_diagnostico(log_loja, log_auto):
    with st.expander("Diagnóstico da leitura (se algo parecer errado, copie e envie)"):
        st.code("LOJA\n" + "\n".join(log_loja) + "\n\nAUTOCARRO\n" + "\n".join(log_auto))


st.title("🚗 Comparador de Estoque")
st.caption("Compara o estoque da loja com o do Autocarro.")

link_loja = st.text_input("Estoque da loja", placeholder="https://jjveiculossc.com.br/estoque")
link_auto = st.text_input("Estoque do Autocarro", placeholder="Link público do estoque no Autocarro")

st.markdown("**Filtros (opcional)**")
c1, c2, c3 = st.columns(3)
cor = c1.text_input("Cor")
km_min = ler_km(c2.text_input("KM mínimo"))
km_max = ler_km(c3.text_input("KM máximo"))

if st.button("COMPARAR ESTOQUES", type="primary"):
    if not link_loja.strip() or not link_auto.strip():
        st.error("Preencha os dois links.")
        st.stop()

    log_loja, log_auto = [], []
    st_loja, st_auto = {}, {}
    try:
        with st.spinner("Coletando o estoque da loja..."):
            loja, log_loja, st_loja = coletar(link_loja)
        if not loja:
            st.error("Não consegui ler o estoque da loja.")
            mostrar_diagnostico(log_loja, log_auto)
            st.stop()
        with st.spinner("Coletando o estoque do Autocarro..."):
            auto, log_auto, st_auto = coletar(link_auto)
        if not auto:
            st.error("Não consegui ler o estoque do Autocarro (pode exigir login).")
            mostrar_diagnostico(log_loja, log_auto)
            st.stop()
    except Exception as e:
        st.error(f"Erro: {e}")
        mostrar_diagnostico(log_loja or coletor_loja.obter_log(), log_auto)
        st.stop()

    for rotulo, stt in (("da loja", st_loja), ("do Autocarro", st_auto)):
        if stt.get("incompleto"):
            st.warning(f"Atenção: a leitura {rotulo} pode estar incompleta "
                       f"({stt.get('motivo')}). O resultado pode mostrar menos carros "
                       "do que o estoque real.")

    partes = []
    if cor.strip():
        partes.append(f"cor {cor.strip()}")
    if km_min is not None:
        partes.append(f"KM a partir de {km_min:,}".replace(",", "."))
    if km_max is not None:
        partes.append(f"KM até {km_max:,}".replace(",", "."))
    if partes:
        loja = filtrar(loja, cor, km_min, km_max)
        auto = filtrar(auto, cor, km_min, km_max)
        if not loja and not auto:
            st.warning("Nenhum veículo passou pelo filtro (o site pode não informar KM/cor).")
            st.stop()
        st.info("Filtro: " + ", ".join(partes))

    r = comparar(loja, auto)

    st.header("Resultado")
    m1, m2, m3 = st.columns(3)
    m1.metric("Autocarro", f"{r['qtd_autocarro']} veículos")
    m2.metric("Loja", f"{r['qtd_loja']} veículos")
    m3.metric("Diferença", abs(r["qtd_autocarro"] - r["qtd_loja"]))

    if not r["so_loja"] and not r["so_autocarro"]:
        st.success("OS ESTOQUES SÃO IGUAIS")
    else:
        st.error(f"Diferença de quantidade: {abs(r['qtd_autocarro'] - r['qtd_loja'])} veículo(s)")

    st.subheader("Estão no AUTOCARRO, mas não estão na LOJA")
    for v in r["so_autocarro"]:
        st.write("• " + nome(v))
    if not r["so_autocarro"]:
        st.caption("(nenhum)")

    st.subheader("Estão na LOJA, mas não estão no AUTOCARRO")
    for v in r["so_loja"]:
        st.write("• " + nome(v))
    if not r["so_loja"]:
        st.caption("(nenhum)")

    if r.get("quase_iguais"):
        st.subheader(f"Provavelmente o MESMO carro — confira ({len(r['quase_iguais'])})")
        for l, a, _ in r["quase_iguais"]:
            st.write("• **Loja:** " + nome(l))
            st.write("   **Autocarro:** " + nome(a))

    with st.expander(f"Encontrados nos dois estoques ({len(r['em_ambos'])})"):
        for l, a in r["em_ambos"]:
            st.write("• " + nome(l).split("  -  ")[0])
            st.caption(f"Loja: {l.get('preco') or '-'}  |  Autocarro: {a.get('preco') or '-'}")

    reais = [d for d in r["divergentes"] if not d[2][0].startswith("PROVÁVEL MESMO CARRO")]
    if reais:
        st.subheader(f"Nos dois, mas com KM/cor diferentes ({len(reais)})")
        for l, a, msgs in reais:
            st.write("• " + nome(l).split("  -  ")[0])
            for msg in msgs:
                st.warning(msg)

    mostrar_diagnostico(log_loja, log_auto)
