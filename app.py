import streamlit as st
import pandas as pd
import sqlite3
import os
import html
from datetime import datetime

# ========= 1) Config da página =========
st.set_page_config(
    page_title="Validação de CIDs",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ========= 2) Google Sheets =========
import gspread
from gspread_dataframe import set_with_dataframe
from google.oauth2.service_account import Credentials

# ========= 3) Credenciais / DB =========
SECRET_PASSWORD = "CID"
DB_PATH = 'validacoes.db'
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
c = conn.cursor()

# Tabela de validações (por nota e CID)
c.execute("""
    CREATE TABLE IF NOT EXISTS validacoes (
        NotaIndex INTEGER,
        CID       TEXT,
        Validou   INTEGER,
        PRIMARY KEY (NotaIndex, CID)
    )
""")
# Tabela de análises (um comentário longo por nota; se quiser, mude para permitir vários)
c.execute("""
    CREATE TABLE IF NOT EXISTS analises (
        NotaIndex INTEGER PRIMARY KEY,
        Comentario TEXT,
        UpdatedAt TEXT
    )
""")
conn.commit()

# ========= 4) Helpers de Google Sheets =========
SHEET_NAME = "Validação de CIDs"        # renomeie se desejar
TAB_VALIDACOES = "Validacoes"
TAB_ANALISES   = "Analises"

REQUIRED_KEYS = [
    "type","project_id","private_key_id","private_key",
    "client_email","client_id","auth_uri","token_uri",
    "auth_provider_x509_cert_url","client_x509_cert_url"
]

def get_gspread_client():
    if "gcp_service_account" not in st.secrets:
        st.error("Falta a seção [gcp_service_account] em st.secrets.")
        return None
    creds_dict = dict(st.secrets["gcp_service_account"])
    missing = [k for k in REQUIRED_KEYS if k not in creds_dict]
    if missing:
        st.error(f"Segredos incompletos: {', '.join(missing)}")
        return None
    scopes = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive"
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    try:
        return gspread.authorize(creds)
    except Exception as e:
        st.error(f"Falha ao autorizar no Google: {e}")
        return None

def open_worksheet(client, sheet_name: str, tab_name: str):
    sh = client.open(sheet_name)
    try:
        ws = sh.worksheet(tab_name)
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title=tab_name, rows="1000", cols="20")
    return ws

def sync_validacoes_to_gsheets(df_admin: pd.DataFrame):
    client = get_gspread_client()
    if client is None:
        return
    with st.spinner("Sincronizando validações → Sheets..."):
        ws = open_worksheet(client, SHEET_NAME, TAB_VALIDACOES)
        export = df_admin[['NotaIndex','Modelo','CID','Validou']].copy()
        ws.clear()
        set_with_dataframe(ws, export)
    st.toast("Validações sincronizadas com sucesso! ✅")

def sync_analises_to_gsheets(Notas: list):
    # Monta DataFrame com análises + trecho da nota para contexto
    df_ana = pd.read_sql_query("SELECT NotaIndex, Comentario, UpdatedAt FROM analises", conn)
    if df_ana.empty:
        df_ana = pd.DataFrame(columns=["NotaIndex","Comentario","UpdatedAt","NotaSnippet"])
    df_ana["NotaSnippet"] = df_ana["NotaIndex"].apply(
        lambda i: (Notas[i][:300] + "…") if 0 <= i < len(Notas) else ""
    )
    client = get_gspread_client()
    if client is None:
        return
    with st.spinner("Sincronizando análises → Sheets..."):
        ws = open_worksheet(client, SHEET_NAME, TAB_ANALISES)
        ws.clear()
        set_with_dataframe(ws, df_ana[["NotaIndex","NotaSnippet","Comentario","UpdatedAt"]])
    st.toast("Análises sincronizadas com sucesso! 📝")

def load_validacoes_from_gsheets():
    client = get_gspread_client()
    if client is None:
        return
    with st.spinner("Carregando validações do Sheets → DB..."):
        sh = client.open(SHEET_NAME)
        ws = sh.worksheet(TAB_VALIDACOES)
        df_sheet = pd.DataFrame(ws.get_all_records())
        expected = {'NotaIndex','Modelo','CID','Validou'}
        if not expected.issubset(df_sheet.columns):
            st.error(f"Colunas esperadas não encontradas em '{TAB_VALIDACOES}'.")
            return
        def parse_bool(x):
            if isinstance(x, str):
                return 1 if x.strip().lower() in ('true','1','yes','sim') else 0
            try:
                return int(bool(x))
            except:
                return 0
        df_sheet['Validou'] = df_sheet['Validou'].apply(parse_bool)

        c.execute("DELETE FROM validacoes")
        for _, row in df_sheet.iterrows():
            c.execute(
                "INSERT OR REPLACE INTO validacoes (NotaIndex,CID,Validou) VALUES (?,?,?)",
                (int(row['NotaIndex']), row['CID'], int(row['Validou']))
            )
        conn.commit()
        carregar_validacoes.clear()
    st.success("✅ Validações trazidas do Sheets.")

def load_analises_from_gsheets():
    client = get_gspread_client()
    if client is None:
        return
    with st.spinner("Carregando análises do Sheets → DB..."):
        sh = client.open(SHEET_NAME)
        ws = sh.worksheet(TAB_ANALISES)
        df_sheet = pd.DataFrame(ws.get_all_records())
        expected = {'NotaIndex','Comentario','UpdatedAt'}
        # NotaSnippet é opcional, só para visualização
        if not expected.issubset(df_sheet.columns):
            st.error(f"Colunas esperadas não encontradas em '{TAB_ANALISES}'.")
            return
        c.execute("DELETE FROM analises")
        for _, row in df_sheet.iterrows():
            idx = int(row['NotaIndex'])
            comentario = str(row['Comentario']) if row['Comentario'] is not None else ""
            updated_at = str(row.get('UpdatedAt') or "")
            c.execute(
                "INSERT OR REPLACE INTO analises (NotaIndex,Comentario,UpdatedAt) VALUES (?,?,?)",
                (idx, comentario, updated_at)
            )
        conn.commit()
    st.success("✅ Análises trazidas do Sheets.")

# ========= 5) Cache e persistência =========
@st.cache_data
def carregar_validacoes():
    dfv = pd.read_sql_query("SELECT NotaIndex,CID,Validou FROM validacoes", conn)
    return {(int(r['NotaIndex']), r['CID']): bool(r['Validou'])
            for _, r in dfv.iterrows()}

def salvar_validacao(idx, cid, validou):
    try:
        c.execute(
            "INSERT OR REPLACE INTO validacoes (NotaIndex,CID,Validou) VALUES (?,?,?)",
            (idx, cid, int(validou))
        )
        conn.commit()
        carregar_validacoes.clear()
    except Exception as e:
        st.error(f"Erro DB (validacao): {e}")

def carregar_analise(idx: int) -> str:
    row = c.execute("SELECT Comentario FROM analises WHERE NotaIndex = ?", (idx,)).fetchone()
    return row[0] if row and row[0] is not None else ""

def salvar_analise(idx: int, texto: str):
    try:
        now = datetime.utcnow().isoformat() + "Z"
        c.execute(
            "INSERT OR REPLACE INTO analises (NotaIndex,Comentario,UpdatedAt) VALUES (?,?,?)",
            (idx, texto, now)
        )
        conn.commit()
        st.toast("Análise salva. 💾", icon="✅")
    except Exception as e:
        st.error(f"Erro DB (analise): {e}")

# ========= 6) Callbacks =========
def callback_checkbox():
    key = st.session_state["_last_changed_key"]
    idx_str, cid = key.split("_", 1)
    salvar_validacao(int(idx_str), cid, st.session_state[key])

def make_callback(key):
    return lambda: (st.session_state.update({"_last_changed_key": key}), callback_checkbox())

def prev_note():
    st.session_state["_nota_atual"] = max(st.session_state.get("_nota_atual", 0) - 1, 0)

def next_note(n_notas: int):
    st.session_state["_nota_atual"] = min(st.session_state.get("_nota_atual", 0) + 1, n_notas - 1)

# ========= 7) Carrega DataFrame =========
try:
    df = pd.read_pickle('df3.pkl')
except FileNotFoundError:
    st.error("Arquivo 'df3.pkl' não encontrado.")
    st.stop()

# Espera-se:
# - Coluna de texto: '25. Evolução Alta'
# - Coluna GOLD: '21. CID de Alta' (lista de CIDs)
# - Várias colunas de modelos que começam por 'API ' contendo listas de CIDs

# Normaliza para formato longo (para validação por CID, única por nota)
api_cols = [col for col in df.columns if col.startswith('API ')]
value_vars = api_cols + ['21. CID de Alta']

df_long = (
    df
    .melt(
        id_vars=['25. Evolução Alta'],
        value_vars=value_vars,
        var_name='Modelo',
        value_name='CIDs'
    )
    .explode('CIDs')
    .rename(columns={'25. Evolução Alta': 'Evolução Alta', 'CIDs': 'CID'})
)
df_long['Evolução Alta'] = df_long['Evolução Alta'].fillna('').astype(str)
df_long.dropna(subset=['CID'], inplace=True)

Notas = df_long['Evolução Alta'].unique().tolist()
n_notas = len(Notas)

prev_map = carregar_validacoes()
df_admin = df_long.copy()
idx_map = {nota: i for i, nota in enumerate(Notas)}
df_admin['NotaIndex'] = df_admin['Evolução Alta'].map(idx_map)
df_admin['Validou'] = df_admin.apply(
    lambda r: prev_map.get((r['NotaIndex'], r['CID']), False),
    axis=1
)

# ========= 8) UI: escolha de modo =========
modo = st.sidebar.radio("Modo de uso", ["Validação (médico)", "Admin"])

# ========= 9) Interface do médico =========
if modo == "Validação (médico)":
    st.title("🩺 Validação de CIDs")

    # Progresso geral
    col1, col2, col3 = st.columns([2, 1, 1])
    with col1:
        cids_validos = pd.read_sql_query("SELECT COUNT(*) FROM validacoes WHERE Validou = 1", conn).iloc[0, 0]
        total_cids = pd.read_sql_query("SELECT COUNT(*) FROM validacoes", conn).iloc[0, 0]
        pct = (cids_validos / total_cids * 100) if total_cids else 0.0
        st.markdown(f"**CIDs validados:** {cids_validos} / {total_cids} ({pct:.2f}%)")
    with col2:
        if st.button("🔃 Trazer validações do Sheets → DB"):
            load_validacoes_from_gsheets()
    with col3:
        if st.button("⬆️ Enviar análises → Sheets"):
            sync_analises_to_gsheets(Notas)

    # Navegação de notas
    progresso = df_admin.groupby('NotaIndex')['Validou'].all()
    pend = progresso[~progresso].index.tolist()
    if pend and st.sidebar.button("▶️ Próxima pendente"):
        st.session_state["_nota_atual"] = pend[0]
        st.experimental_rerun()

    idx = st.sidebar.number_input(
        "Registro (nota)",
        0, n_notas - 1,
        st.session_state.get("_nota_atual", 0),
        key="_nota_atual"
    )
    st.sidebar.caption(f"{idx+1} de {n_notas}")

    # Mostra nota
    safe_text = html.escape(Notas[idx])
    st.markdown(
        f"<div style='border:1px solid #ddd; padding:10px; "
        f"border-radius:5px; background:#f9f9f9; font-size:0.95rem'>{safe_text}</div>",
        unsafe_allow_html=True
    )

    # Seções GOLD x Preditos
    gold_cids = sorted(
        df_admin[(df_admin['NotaIndex'] == idx) & (df_admin['Modelo'] == '21. CID de Alta')]['CID']
        .dropna().unique().tolist()
    )
    model_cids = sorted(
        df_admin[(df_admin['NotaIndex'] == idx) & (df_admin['Modelo'] != '21. CID de Alta')]['CID']
        .dropna().unique().tolist()
    )

    st.markdown("### 🟨 GOLD (CID de Alta)")
    if gold_cids:
        st.markdown(", ".join(f"**{cid}**" for cid in gold_cids))
    else:
        st.caption("Sem códigos GOLD nesta nota.")

    st.markdown("### 🟦 CIDs propostos pelos modelos (união, sem duplicatas)")
    # União para validação única por CID
    union_cids = sorted(set(gold_cids).union(set(model_cids)))
    cols = st.columns(3)
    for i, cid in enumerate(union_cids):
        key = f"{idx}_{cid}"
        if key not in st.session_state:
            st.session_state[key] = prev_map.get((idx, cid), False)
        # destaca checkbox de CID que está no GOLD
        label = f"{cid} ⭐" if cid in gold_cids else cid
        cols[i % 3].checkbox(label, key=key, on_change=make_callback(key))

    st.markdown("---")
    st.markdown("### 📝 Análise clínica / justificativa (salva por nota)")
    # Textarea com valor existente (se houver)
    default_txt = carregar_analise(idx)
    new_txt = st.text_area(
        "Escreva aqui sua análise (motivo de aceite/recusa; observações clínicas; códigos alternativos, etc.)",
        value=default_txt,
        height=180
    )
    a1, a2, a3 = st.columns([1,1,1])
    if a1.button("💾 Salvar análise"):
        salvar_analise(idx, new_txt)
    if a2.button("⬆️ Enviar análises ao Sheets"):
        salvar_analise(idx, new_txt)
        sync_analises_to_gsheets(Notas)
    if a3.button("➡️ Salvar e próxima"):
        salvar_analise(idx, new_txt)
        next_note(n_notas)
        st.experimental_rerun()

    # Navegação inferior
    nav1, nav2, nav3 = st.columns(3)
    nav1.button("◀️ Anterior", on_click=prev_note)
    nav2.button("Próxima ▶️", on_click=lambda: next_note(n_notas))
    if nav3.button("🔄 Enviar validações → Sheets"):
        sync_validacoes_to_gsheets(df_admin)

# ========= 10) Interface Admin =========
elif modo == "Admin":
    pwd = st.sidebar.text_input("🔒 Senha Admin", type="password")
    if pwd != SECRET_PASSWORD:
        st.error("Senha incorreta.")
        st.stop()

    st.sidebar.markdown("### Ações Admin")
    if st.sidebar.button("🔄 Sincronizar validações → Sheets"):
        sync_validacoes_to_gsheets(df_admin)
    if st.sidebar.button("🔃 Trazer validações do Sheets → DB"):
        load_validacoes_from_gsheets()
    if st.sidebar.button("⬆️ Enviar análises → Sheets"):
        sync_analises_to_gsheets(Notas)
    if st.sidebar.button("⬇️ Trazer análises do Sheets → DB"):
        load_analises_from_gsheets()
    if st.sidebar.button("🧹 Zerar validações"):
        c.execute("DELETE FROM validacoes")
        conn.commit()
        carregar_validacoes.clear()
        df_empty = pd.DataFrame(columns=['NotaIndex', 'Modelo', 'CID', 'Validou'])
        sync_validacoes_to_gsheets(df_empty)
        st.experimental_rerun()
    if st.sidebar.button("🧼 Zerar análises"):
        c.execute("DELETE FROM analises")
        conn.commit()
        st.experimental_rerun()

    st.title("👓 Visão Administrativa")
    st.subheader("Progresso por Nota")
    st.dataframe(df_admin.groupby('NotaIndex')['Validou'].agg(total='count', validados='sum'))
    st.subheader("Progresso por Modelo")
    st.dataframe(df_admin.groupby('Modelo')['Validou'].agg(total='count', validados='sum'))
    st.subheader("Tabela completa (validações)")
    st.dataframe(df_admin[['NotaIndex','Modelo','CID','Validou']])
