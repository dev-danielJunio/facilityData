"""
app.py — Preenchimento de planilhas via CNPJ e/ou CEP.
Execute: python app.py  |  Acesse: http://localhost:5000
"""

import io, json, os, queue, re, random, threading, time, webbrowser
from pathlib import Path

import pandas as pd
import requests
from flask import Flask, Response, jsonify, render_template, request, send_file
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
UPLOAD_FOLDER = Path("uploads")
UPLOAD_FOLDER.mkdir(exist_ok=True)

_progress_queues: dict = {}
_results: dict = {}
_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Campos por CNPJ
# ---------------------------------------------------------------------------
CAMPOS_CNPJ = {
    "Nome / Razão Social":        {"keys": ["razao_social"],        "grupo": "Dados Cadastrais", "cobertura": "alta"},
    "Sobrenome / Nome Fantasia":  {"keys": ["nome_fantasia"],       "grupo": "Dados Cadastrais", "cobertura": "alta"},
    "Email":                      {"keys": ["email"],               "grupo": "Contato",          "cobertura": "media", "nota": "Disponível em ~40% dos CNPJs"},
    "Whatsapp":                   {"keys": ["telefone"],            "grupo": "Contato",          "cobertura": "baixa", "nota": "APIs públicas não fornecem este dado"},
    "Telefone":                   {"keys": ["telefone"],            "grupo": "Contato",          "cobertura": "baixa", "nota": "APIs públicas não fornecem este dado"},
    "Inscrição Estadual":         {"keys": ["inscricao_estadual"],  "grupo": "Dados Cadastrais", "cobertura": "baixa", "nota": "Raramente disponível nas APIs públicas"},
    "Inscrição Municipal":        {"keys": ["inscricao_municipal"], "grupo": "Dados Cadastrais", "cobertura": "baixa", "nota": "Raramente disponível nas APIs públicas"},
    "Endereço":                   {"keys": ["logradouro"],          "grupo": "Endereço",         "cobertura": "alta"},
    "Número":                     {"keys": ["numero"],              "grupo": "Endereço",         "cobertura": "alta"},
    "Complemento (Sem virgulas)": {"keys": ["complemento"],         "grupo": "Endereço",         "cobertura": "alta"},
    "Bairro":                     {"keys": ["bairro"],              "grupo": "Endereço",         "cobertura": "alta"},
    "CEP":                        {"keys": ["cep"],                 "grupo": "Endereço",         "cobertura": "alta"},
    "Cidade":                     {"keys": ["municipio"],           "grupo": "Endereço",         "cobertura": "alta"},
    "Estado":                     {"keys": ["uf"],                  "grupo": "Endereço",         "cobertura": "alta"},
    "Entrega Razão Social":       {"keys": ["razao_social"],        "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Logradouro":         {"keys": ["logradouro"],          "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Número":             {"keys": ["numero"],              "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Complemento":        {"keys": ["complemento"],         "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Bairro":             {"keys": ["bairro"],              "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega CEP":                {"keys": ["cep"],                 "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Cidade":             {"keys": ["municipio"],           "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Estado":             {"keys": ["uf"],                  "grupo": "Endereço Entrega", "cobertura": "alta"},
}

CAMPOS_CEP = {
    "Endereço":                   {"keys": ["logradouro"], "grupo": "Endereço",         "cobertura": "alta"},
    "Bairro":                     {"keys": ["bairro"],     "grupo": "Endereço",         "cobertura": "alta"},
    "Cidade":                     {"keys": ["municipio"],  "grupo": "Endereço",         "cobertura": "alta"},
    "Estado":                     {"keys": ["uf"],         "grupo": "Endereço",         "cobertura": "alta"},
    "Complemento (Sem virgulas)": {"keys": ["complemento"],"grupo": "Endereço",         "cobertura": "media", "nota": "Disponível apenas em CEPs de logradouros específicos"},
    "Entrega Logradouro":         {"keys": ["logradouro"], "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Bairro":             {"keys": ["bairro"],     "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Cidade":             {"keys": ["municipio"],  "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Estado":             {"keys": ["uf"],         "grupo": "Endereço Entrega", "cobertura": "alta"},
    "Entrega Complemento":        {"keys": ["complemento"],"grupo": "Endereço Entrega", "cobertura": "media", "nota": "Disponível apenas em CEPs de logradouros específicos"},
}

EMPTY_CNPJ = {k: "" for k in [
    "razao_social","nome_fantasia","email","telefone","logradouro","numero",
    "complemento","bairro","cep","municipio","uf","inscricao_estadual","inscricao_municipal",
]}
EMPTY_CEP = {"logradouro":"","bairro":"","municipio":"","uf":"","complemento":""}

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 Safari/17.4",
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def eh_vazio(v) -> bool:
    return pd.isna(v) or str(v).strip() == ""

def limpar_doc(raw) -> str:
    if pd.isna(raw): return ""
    d = re.sub(r"\D", "", str(raw))
    return d.zfill(14) if d else ""

def limpar_cep(raw) -> str:
    if pd.isna(raw): return ""
    d = re.sub(r"\D", "", str(raw))
    return d if len(d) == 8 else ""

def validar_cnpj(cnpj: str) -> bool:
    cnpj = re.sub(r"\D", "", cnpj)
    if len(cnpj) != 14 or len(set(cnpj)) == 1: return False
    def dv(cn, ps): r = sum(int(a)*b for a,b in zip(cn,ps)) % 11; return 0 if r<2 else 11-r
    return cnpj[-2:] == f"{dv(cnpj[:12],[5,4,3,2,9,8,7,6,5,4,3,2])}{dv(cnpj[:13],[6,5,4,3,2,9,8,7,6,5,4,3,2])}"

def detectar_col_doc(df: pd.DataFrame) -> str:
    for c in df.columns:
        if re.search(r"cpf.*cnpj|cnpj|cpf", c, re.I): return c
    melhor, score = "", 0
    for c in df.columns:
        s = df[c].dropna().astype(str).apply(lambda v: bool(re.match(r"^\D*\d{11,14}\D*$", v))).sum()
        if s > score: score, melhor = s, c
    return melhor

def detectar_col_cep(df: pd.DataFrame, excluir: list = []) -> str:
    for c in df.columns:
        if c in excluir: continue
        if re.search(r"\bcep\b", c, re.I) and not re.search(r"entrega", c, re.I):
            return c
    return ""

# ---------------------------------------------------------------------------
# Organização
# ---------------------------------------------------------------------------
def organizar_df(df: pd.DataFrame, col_doc: str, opcoes: dict) -> tuple:
    rel = {"total_antes": len(df)}

    if opcoes.get("remover_linhas_vazias", True):
        antes = len(df)
        df = df[~df.apply(lambda r: all(eh_vazio(v) for v in r), axis=1)].reset_index(drop=True)
        rel["linhas_vazias_removidas"] = antes - len(df)

    if opcoes.get("remover_sem_documento", True):
        antes = len(df)
        df = df[df[col_doc].apply(lambda v: bool(limpar_doc(v)))].reset_index(drop=True)
        rel["sem_documento_removidos"] = antes - len(df)

    if opcoes.get("remover_duplicatas", True):
        antes = len(df)
        df["_score"] = df.apply(lambda r: sum(1 for v in r if not eh_vazio(v)), axis=1)
        df["_doc_key"] = df[col_doc].apply(limpar_doc)
        # Só deduplica linhas que têm documento; linhas sem doc são sempre mantidas
        tem_doc = df["_doc_key"] != ""
        df_com_doc = (df[tem_doc]
                      .sort_values("_score", ascending=False)
                      .drop_duplicates(subset=["_doc_key"], keep="first"))
        df_sem_doc = df[~tem_doc]
        df = pd.concat([df_com_doc, df_sem_doc]).drop(columns=["_score","_doc_key"]).reset_index(drop=True)
        rel["duplicatas_removidas"] = antes - len(df)

    if opcoes.get("padronizar_texto", True):
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].apply(lambda v: re.sub(r" {2,}", " ", str(v).strip()) if not eh_vazio(v) else v)
        rel["texto_padronizado"] = True

    if opcoes.get("formatar_cep", True):
        cep_cols = [c for c in df.columns if re.search(r"\bcep\b", c, re.I)]
        for col in cep_cols:
            df[col] = df[col].apply(lambda v: (
                f"{re.sub(r'[^0-9]','',str(v))[:5]}-{re.sub(r'[^0-9]','',str(v))[5:]}"
                if not eh_vazio(v) and len(re.sub(r"[^0-9]","",str(v))) == 8 else v
            ))
        rel["colunas_cep_formatadas"] = len(cep_cols)

    if opcoes.get("formatar_cnpj", True):
        def fmt_doc(v):
            if eh_vazio(v): return v
            d = re.sub(r"\D","",str(v))
            if len(d)==14: return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
            if len(d)==11: return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
            return v
        df[col_doc] = df[col_doc].apply(fmt_doc)
        rel["cnpj_formatado"] = True

    if opcoes.get("padronizar_uf", True):
        for col in [c for c in df.columns if re.search(r"\bestado\b|^uf$|entrega estado", c, re.I)]:
            df[col] = df[col].apply(lambda v: str(v).upper().strip() if not eh_vazio(v) else v)
        rel["uf_maiusculas"] = True

    if opcoes.get("ordenar", True):
        col_nome = next((c for c in df.columns if re.search(r"nome|raz.o social", c, re.I)), None)
        df["_valido"] = df[col_doc].apply(lambda v: 0 if validar_cnpj(limpar_doc(v)) else 1)
        df["_score"]  = df.apply(lambda r: -sum(1 for v in r if not eh_vazio(v)), axis=1)
        sort_cols = ["_valido","_score"] + ([col_nome] if col_nome else [])
        df = df.sort_values(sort_cols).drop(columns=["_valido","_score"]).reset_index(drop=True)
        rel["ordenado"] = True

    df = df.fillna("")
    rel["total_depois"] = len(df)
    return df, rel

# ---------------------------------------------------------------------------
# HTTP session (por thread)
# ---------------------------------------------------------------------------
_tls = threading.local()

def sess():
    if not hasattr(_tls, "s"):
        s = requests.Session()
        a = HTTPAdapter(max_retries=Retry(total=1, backoff_factor=0.3, status_forcelist=[500,502,503,504]))
        s.mount("https://", a)
        s.mount("http://", a)
        _tls.s = s
    return _tls.s

def hdrs():
    return {"User-Agent": random.choice(USER_AGENTS), "Accept": "application/json"}

# ---------------------------------------------------------------------------
# APIs CNPJ
# ---------------------------------------------------------------------------
def _brasilapi_cnpj(cnpj):
    try:
        r = sess().get(f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}", headers=hdrs(), timeout=12)
        if r.status_code == 200:
            d = r.json()
            return {**EMPTY_CNPJ,
                    "razao_social": d.get("razao_social",""),
                    "nome_fantasia": d.get("nome_fantasia",""),
                    "email": d.get("email",""),
                    "telefone": (d.get("ddd_telefone_1") or "").strip(),
                    "logradouro": d.get("logradouro",""),
                    "numero": d.get("numero",""),
                    "complemento": d.get("complemento",""),
                    "bairro": d.get("bairro",""),
                    "cep": d.get("cep",""),
                    "municipio": d.get("municipio",""),
                    "uf": d.get("uf",""),
                    "status": "BrasilAPI"}
        if r.status_code == 404:
            return {**EMPTY_CNPJ, "status": "NAO_ENCONTRADO"}
    except:
        pass
    return None

def _receitaws(cnpj):
    try:
        r = sess().get(f"https://receitaws.com.br/v1/cnpj/{cnpj}", headers=hdrs(), timeout=15)
        if r.status_code == 200:
            d = r.json()
            if d.get("status") == "ERROR":
                return {**EMPTY_CNPJ, "status": "NAO_ENCONTRADO"}
            tel = d.get("telefone","").split("/")[0].strip() if d.get("telefone") else ""
            return {**EMPTY_CNPJ,
                    "razao_social": d.get("nome",""),
                    "nome_fantasia": d.get("fantasia",""),
                    "email": d.get("email",""),
                    "telefone": tel,
                    "logradouro": d.get("logradouro",""),
                    "numero": d.get("numero",""),
                    "complemento": d.get("complemento",""),
                    "bairro": d.get("bairro",""),
                    "cep": d.get("cep",""),
                    "municipio": d.get("municipio",""),
                    "uf": d.get("uf",""),
                    "status": "ReceitaWS"}
    except:
        pass
    return None

def _cnpja(cnpj):
    try:
        r = sess().get(f"https://open.cnpja.com/office/{cnpj}", headers=hdrs(), timeout=12)
        if r.status_code == 200:
            d = r.json()
            a = d.get("address",{})
            em = d.get("emails",[])
            ph = d.get("phones",[])
            return {**EMPTY_CNPJ,
                    "razao_social": d.get("company",{}).get("name",""),
                    "nome_fantasia": d.get("alias",""),
                    "email": em[0].get("address","") if em else "",
                    "telefone": ph[0].get("number","") if ph else "",
                    "logradouro": a.get("street",""),
                    "numero": a.get("number",""),
                    "complemento": a.get("details",""),
                    "bairro": a.get("district",""),
                    "cep": a.get("zip",""),
                    "municipio": a.get("city",""),
                    "uf": a.get("state",""),
                    "status": "CNPJA"}
        if r.status_code == 404:
            return {**EMPTY_CNPJ, "status": "NAO_ENCONTRADO"}
    except:
        pass
    return None

def consultar_cnpj(cnpj: str) -> dict:
    if not cnpj: return {**EMPTY_CNPJ, "status": "VAZIO"}
    if not validar_cnpj(cnpj): return {**EMPTY_CNPJ, "status": "INVALIDO"}
    # Tenta cada API em sequência; sleep curto apenas quando uma falha
    for api in [_brasilapi_cnpj, _receitaws, _cnpja]:
        r = api(cnpj)
        if r: return r
        time.sleep(random.uniform(0.2, 0.5))
    return {**EMPTY_CNPJ, "status": "FALHA"}

# ---------------------------------------------------------------------------
# APIs CEP
# ---------------------------------------------------------------------------
def _viacep(cep: str):
    try:
        r = sess().get(f"https://viacep.com.br/ws/{cep}/json/", headers=hdrs(), timeout=8)
        if r.status_code == 200:
            d = r.json()
            if d.get("erro"):
                return {**EMPTY_CEP, "status": "NAO_ENCONTRADO"}
            return {**EMPTY_CEP,
                    "logradouro": d.get("logradouro",""),
                    "complemento": d.get("complemento",""),
                    "bairro": d.get("bairro",""),
                    "municipio": d.get("localidade",""),
                    "uf": d.get("uf",""),
                    "status": "ViaCEP"}
    except:
        pass
    return None

def _brasilapi_cep(cep: str):
    try:
        r = sess().get(f"https://brasilapi.com.br/api/cep/v2/{cep}", headers=hdrs(), timeout=8)
        if r.status_code == 200:
            d = r.json()
            return {**EMPTY_CEP,
                    "logradouro": d.get("street",""),
                    "complemento": "",
                    "bairro": d.get("neighborhood",""),
                    "municipio": d.get("city",""),
                    "uf": d.get("state",""),
                    "status": "BrasilAPI-CEP"}
        if r.status_code == 404:
            return {**EMPTY_CEP, "status": "NAO_ENCONTRADO"}
    except:
        pass
    return None

def _opencep(cep: str):
    try:
        r = sess().get(f"https://opencep.com/v1/{cep}", headers=hdrs(), timeout=8)
        if r.status_code == 200:
            d = r.json()
            return {**EMPTY_CEP,
                    "logradouro": d.get("logradouro",""),
                    "complemento": d.get("complemento",""),
                    "bairro": d.get("bairro",""),
                    "municipio": d.get("localidade",""),
                    "uf": d.get("uf",""),
                    "status": "OpenCEP"}
    except:
        pass
    return None

# Cache global de CEPs — persiste entre jobs
_cep_cache: dict = {}
_cep_cache_lock = threading.Lock()

def consultar_cep(cep: str) -> dict:
    if not cep: return {**EMPTY_CEP, "status": "VAZIO"}
    cep = re.sub(r"\D", "", cep)
    if len(cep) != 8: return {**EMPTY_CEP, "status": "CEP_INVALIDO"}

    # Verifica cache global primeiro
    with _cep_cache_lock:
        if cep in _cep_cache:
            return _cep_cache[cep]

    # Dispara as 3 APIs em paralelo — vence a primeira que responder com sucesso
    result = [None]
    done = threading.Event()

    def race(api):
        if done.is_set():
            return
        r = api(cep)
        if r and r.get("status","").startswith(("ViaCEP","BrasilAPI","OpenCEP")):
            if not done.is_set():
                result[0] = r
                done.set()

    threads = [threading.Thread(target=race, args=(a,), daemon=True)
               for a in [_viacep, _brasilapi_cep, _opencep]]
    for t in threads:
        t.start()
    done.wait(timeout=10)

    out = result[0] or {**EMPTY_CEP, "status": "FALHA"}

    with _cep_cache_lock:
        _cep_cache[cep] = out

    return out

# ---------------------------------------------------------------------------
# Job principal
# ---------------------------------------------------------------------------
def run_job(job_id: str, df: pd.DataFrame, col_doc: str, col_cep: str,
            workers: int, modo: str,
            campos_cnpj: list, campos_cep: list,
            opcoes_org: dict):
    q = _progress_queues[job_id]
    def emit(ev, data): q.put(f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n")

    emit("stage", {"msg": "Organizando e limpando a planilha..."})
    df, rel_org = organizar_df(df.copy(), col_doc, opcoes_org)
    emit("org_done", rel_org)

    total = len(df)
    done_cnpj = 0; ok_cnpj = 0; falhas_cnpj = 0; inv_cnpj = 0
    done_cep  = 0; ok_cep  = 0; falhas_cep  = 0; inv_cep  = 0

    sem  = threading.Semaphore(workers)
    lock = threading.Lock()
    threads = []

    # ── Etapa CNPJ ──────────────────────────────────────────────────────────
    if modo in ("cnpj", "ambos") and campos_cnpj:
        emit("stage", {"msg": "Consultando CNPJs/CPFs nas APIs..."})
        cols_cnpj_ativas = [c for c in df.columns if c in campos_cnpj and c in CAMPOS_CNPJ]
        df["_doc"] = df[col_doc].apply(limpar_doc)
        inv_cnpj = int(df["_doc"].apply(lambda c: not c or not validar_cnpj(c)).sum())

        tarefas_cnpj = []
        cache_cnpj: dict = {}
        for idx, row in df.iterrows():
            doc = row["_doc"]
            if not doc or not validar_cnpj(doc): continue
            faltam = [c for c in cols_cnpj_ativas if eh_vazio(row.get(c,""))]
            if faltam: tarefas_cnpj.append((idx, doc, faltam))

        emit("start_cnpj", {"total": len(tarefas_cnpj), "invalidos": inv_cnpj})

        def task_cnpj(idx, doc, faltam):
            nonlocal done_cnpj, ok_cnpj, falhas_cnpj
            with sem:
                with lock:
                    cached = cache_cnpj.get(doc)
                if cached is None:
                    data = consultar_cnpj(doc)
                    with lock:
                        cache_cnpj[doc] = data
                else:
                    data = cached
                filled = []
                for col in faltam:
                    for key in CAMPOS_CNPJ.get(col,{}).get("keys",[]):
                        val = data.get(key,"")
                        if val and str(val).strip():
                            with lock: df.at[idx, col] = str(val).strip()
                            filled.append(col); break
                with lock:
                    done_cnpj += 1
                    st = data.get("status","")
                    if st.startswith(("BrasilAPI","ReceitaWS","CNPJA")): ok_cnpj += 1
                    elif st in ("FALHA","NAO_ENCONTRADO"): falhas_cnpj += 1
                    emit("progress", {
                        "tipo": "cnpj", "done": done_cnpj, "total": len(tarefas_cnpj),
                        "ref": doc, "status": st, "filled": filled,
                        "ok": ok_cnpj, "falhas": falhas_cnpj,
                        "pct": round(done_cnpj/len(tarefas_cnpj)*100) if tarefas_cnpj else 100,
                    })

        for idx, doc, faltam in tarefas_cnpj:
            t = threading.Thread(target=task_cnpj, args=(idx, doc, faltam))
            threads.append(t); t.start()
        for t in threads: t.join()
        threads.clear()
        df.drop(columns=["_doc"], errors="ignore", inplace=True)

    # ── Etapa CEP ───────────────────────────────────────────────────────────
    if modo in ("cep", "ambos") and campos_cep and col_cep:
        emit("stage", {"msg": "Consultando CEPs nas APIs..."})
        cols_cep_ativas = [c for c in df.columns if c in campos_cep and c in CAMPOS_CEP]
        df["_cep"] = df[col_cep].apply(limpar_cep)
        inv_cep = int(df["_cep"].apply(lambda c: not c or len(c) != 8).sum())

        tarefas_cep = []
        for idx, row in df.iterrows():
            cep = row["_cep"]
            if not cep or len(cep) != 8: continue
            faltam = [c for c in cols_cep_ativas if eh_vazio(row.get(c,""))]
            if faltam: tarefas_cep.append((idx, cep, faltam))

        emit("start_cep", {"total": len(tarefas_cep), "invalidos": inv_cep})

        def task_cep(idx, cep, faltam):
            nonlocal done_cep, ok_cep, falhas_cep
            with sem:
                # Cache global já é consultado dentro de consultar_cep()
                data = consultar_cep(cep)
                filled = []
                for col in faltam:
                    for key in CAMPOS_CEP.get(col,{}).get("keys",[]):
                        val = data.get(key,"")
                        if val and str(val).strip():
                            with lock: df.at[idx, col] = str(val).strip()
                            filled.append(col); break
                with lock:
                    done_cep += 1
                    st = data.get("status","")
                    if st.startswith(("ViaCEP","BrasilAPI-CEP","OpenCEP")): ok_cep += 1
                    elif st in ("FALHA","NAO_ENCONTRADO"): falhas_cep += 1
                    emit("progress", {
                        "tipo": "cep", "done": done_cep, "total": len(tarefas_cep),
                        "ref": cep, "status": st, "filled": filled,
                        "ok": ok_cep, "falhas": falhas_cep,
                        "pct": round(done_cep/len(tarefas_cep)*100) if tarefas_cep else 100,
                    })

        for idx, cep, faltam in tarefas_cep:
            t = threading.Thread(target=task_cep, args=(idx, cep, faltam))
            threads.append(t); t.start()
        for t in threads: t.join()
        threads.clear()
        df.drop(columns=["_cep"], errors="ignore", inplace=True)

    # ── Organização final + salva ────────────────────────────────────────────
    emit("stage", {"msg": "Aplicando organização final..."})
    organizar_df(df, col_doc, {
        "remover_linhas_vazias": False, "remover_sem_documento": False, "remover_duplicatas": False,
        "padronizar_texto": opcoes_org.get("padronizar_texto", True),
        "formatar_cep":     opcoes_org.get("formatar_cep", True),
        "formatar_cnpj":    opcoes_org.get("formatar_cnpj", True),
        "padronizar_uf":    opcoes_org.get("padronizar_uf", True),
        "ordenar":          opcoes_org.get("ordenar", True),
    })

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Clientes")
    buf.seek(0)
    with _lock: _results[job_id] = buf.read()

    emit("done", {
        "job_id": job_id,
        "ok_cnpj": ok_cnpj, "falhas_cnpj": falhas_cnpj, "inv_cnpj": inv_cnpj,
        "ok_cep":  ok_cep,  "falhas_cep":  falhas_cep,  "inv_cep":  inv_cep,
        "total": total, "org": rel_org,
    })
    q.put(None)

# ---------------------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------------------
@app.route("/")
def index(): return render_template("index.html")

@app.route("/campos_info")
def campos_info_route():
    return jsonify({"cnpj": CAMPOS_CNPJ, "cep": CAMPOS_CEP})

@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files: return jsonify(error="Nenhum arquivo enviado."), 400
    f = request.files["file"]
    ext = Path(f.filename).suffix.lower()
    if ext not in (".xlsx",".xls",".csv"): return jsonify(error="Formato inválido."), 400
    raw = f.read()
    try:
        df = pd.read_csv(io.BytesIO(raw), dtype=str) if ext==".csv" else pd.read_excel(io.BytesIO(raw), dtype=str)
    except Exception as e: return jsonify(error=f"Erro ao ler: {e}"), 400

    col_doc = detectar_col_doc(df)
    if not col_doc: return jsonify(error="Não encontrei coluna de CNPJ/CPF."), 400
    col_cep = detectar_col_cep(df, excluir=[col_doc])

    df["_d"] = df[col_doc].apply(limpar_doc)
    total = len(df)
    validos   = int(df["_d"].apply(lambda c: bool(c) and validar_cnpj(c)).sum())
    invalidos = total - validos
    linhas_vazias = int(df.apply(lambda r: all(eh_vazio(v) for v in r), axis=1).sum())
    duplicatas    = int(df[df["_d"]!=""]["_d"].duplicated().sum())

    cols_cnpj_disp = [c for c in df.columns if c in CAMPOS_CNPJ]
    cols_cep_disp  = [c for c in df.columns if c in CAMPOS_CEP]

    todos_disp = list(dict.fromkeys(cols_cnpj_disp + cols_cep_disp))
    vazios_por_campo = {col: int(df[col].apply(eh_vazio).sum()) for col in todos_disp if col in df.columns}

    ceps_validos = 0
    if col_cep and col_cep in df.columns:
        ceps_validos = int(df[col_cep].apply(
            lambda v: len(re.sub(r"\D","",str(v)))==8 if not eh_vazio(v) else False
        ).sum())

    df.drop(columns=["_d"], inplace=True)

    import tempfile, pickle
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pkl", dir=str(UPLOAD_FOLDER))
    pickle.dump(df, tmp); tmp.close()

    return jsonify({
        "tmp_path": tmp.name, "col_doc": col_doc, "col_cep": col_cep,
        "total": total, "validos": validos, "invalidos": invalidos,
        "linhas_vazias": linhas_vazias, "duplicatas": duplicatas,
        "ceps_validos": ceps_validos,
        "cols_cnpj_disp": cols_cnpj_disp,
        "cols_cep_disp": cols_cep_disp,
        "vazios_por_campo": vazios_por_campo,
        "preview": df.head(8).fillna("").astype(str).to_dict(orient="records"),
        "cols": list(df.columns),
    })

@app.route("/process", methods=["POST"])
def process():
    import pickle, uuid
    body = request.get_json()
    tmp_path    = body.get("tmp_path","")
    col_doc     = body.get("col_doc","")
    col_cep     = body.get("col_cep","")
    workers     = max(1, min(int(body.get("workers",6)), 12))
    modo        = body.get("modo","cnpj")
    campos_cnpj = body.get("campos_cnpj",[])
    campos_cep  = body.get("campos_cep",[])
    opcoes_org  = body.get("opcoes_org",{})

    if not tmp_path or not Path(tmp_path).exists():
        return jsonify(error="Sessão expirada."), 400
    if not campos_cnpj and not campos_cep:
        return jsonify(error="Selecione ao menos um campo para preencher."), 400

    with open(tmp_path,"rb") as fh: df = pickle.load(fh)
    os.unlink(tmp_path)

    job_id = str(uuid.uuid4())
    with _lock: _progress_queues[job_id] = queue.Queue()

    threading.Thread(
        target=run_job,
        args=(job_id, df, col_doc, col_cep, workers, modo, campos_cnpj, campos_cep, opcoes_org),
        daemon=True
    ).start()
    return jsonify({"job_id": job_id})

@app.route("/stream/<job_id>")
def stream(job_id):
    def generate():
        q = _progress_queues.get(job_id)
        if not q:
            yield 'event: error\ndata: {"msg":"Job não encontrado"}\n\n'; return
        while True:
            item = q.get()
            if item is None: break
            yield item
        with _lock: _progress_queues.pop(job_id, None)
    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.route("/download/<job_id>")
def download(job_id):
    with _lock: data = _results.get(job_id)
    if not data: return "Não encontrado.", 404
    return send_file(io.BytesIO(data), as_attachment=True,
                     download_name="clientes_preenchidos.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

if __name__ == "__main__":
    webbrowser.open("http://localhost:5000")
    app.run(debug=False, port=5000, threaded=True)
