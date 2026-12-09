"""
Arquivo histórico do painel: todas as licitações do portal, com a linha do tempo
de cada uma (marcação, adiamentos, remarcações) e as mudanças que o coletor percebe.

De onde vem cada coisa:
- Lista de licitações: a mesma API pública (todas, desde 2016).
- Linha do tempo do passado: os AVISOS em PDF anexados no portal. Cada aviso traz a
  data da sessão, o dia em que foi assinado e, quando é adiamento, o motivo.
- Mudanças daqui pra frente: a cada coleta o coletor compara data/hora/status com a
  coleta anterior (dados/estado.json) e anota o que mudou (dados/mudancas.json).

Os PDFs antigos são lidos aos poucos (LIMITE_PDFS por coleta), dos mais recentes para
os mais antigos, e ficam guardados no cache. Em poucos dias o passado inteiro fica lido.
"""

import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
from datetime import datetime, timedelta

from objeto import resumir_objeto

LIMITE_PDFS = int(os.environ.get("HIST_LIMITE", "300"))  # PDFs novos lidos por coleta

MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "março": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}

SIGLAS = [
    ("LICITACAO ELETRONICA", "LE"), ("LICITACAO PRESENCIAL", "LP"),
    ("PREGAO ELETRONICO", "PE"), ("PREGAO PRESENCIAL", "PP"),
    ("CONTRATACAO DIRETA", "CD"), ("ATA DE REGISTRO", "ARP"),
    ("CONCORRENCIA", "CC"), ("CHAMAMENTO", "CP"),
]


def _sem_acento(s, ctx):
    return ctx.sem_acento(s or "").upper()


def sigla_de(modalidade, ctx):
    m = _sem_acento(modalidade, ctx)
    for chave, sigla in SIGLAS:
        if chave in m:
            return sigla
    return ""


# ------------------------------------------------------------------ leitura dos avisos

RX_DATA = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d\s?\d\s?\d\s?\d)")
RX_HORA = re.compile(r"(\d{1,2})\s*(?:h|:)\s*(\d{2})?", re.I)
RX_ROTULO_SESSAO = re.compile(
    r"(?:DATA\s+(?:DA|DE)\s+(?:SESS[ÃA]O|ABERTURA|REALIZA)|DISPUTA|ABERTURA\s+DAS\s+PROPOSTAS|\bno\s+dia\b|\bdo\s+dia\b)", re.I)
RX_ASSINADO = re.compile(
    r"S[ãa]o\s+Lu[ií]s\s*(?:\(\s*MA\s*\)|/\s*MA|[-–]\s*MA)?\s*,?\s*(?:em\s+)?(\d{1,2})\s*(?:º|°)?\s+de\s+"
    r"([A-Za-zçÇ]+)\s+de\s+(\d{4})", re.I)
RX_MOTIVO = re.compile(
    r"MOTIVO\s+D[OA]S?\s+(?:ADIAMENTO|REMARCA\w*|SUSPENS\w*|ALTERA\w*)\s*:\s*(.{4,260}?)"
    r"(?=\s+(?:ID\s*n|Local\s+de|Edital\s+e|Informa[çc]|Licita[çc][ãa]o\s+n|Data\s+d)|$)", re.I)


def _data_hora_sessao(t):
    """Data e hora da sessão escritas no aviso: ('02/12/2026', '9h') ou ('', '')."""
    for rot in RX_ROTULO_SESSAO.finditer(t):
        janela = t[rot.end(): rot.end() + 140]
        d = RX_DATA.search(janela)
        if not d:
            continue
        resto = janela.replace(d.group(0), " ")
        h = RX_HORA.search(resto) or RX_HORA.search(t[max(0, rot.start() - 30): rot.start()])
        ano = d.group(3).replace(" ", "")
        data = f"{int(d.group(1)):02d}/{int(d.group(2)):02d}/{ano}"
        hora = ""
        if h and int(h.group(1)) < 24:
            hora = f"{int(h.group(1))}h{h.group(2)}" if h.group(2) and h.group(2) != "00" else f"{int(h.group(1))}h"
        return data, hora
    return "", ""


def ler_aviso(texto, nome_arquivo, ctx):
    """Tudo o que interessa num aviso, num dicionário pequeno (vai para o cache)."""
    t = re.sub(r"\s+", " ", texto or "")
    nome = _sem_acento(nome_arquivo, ctx)
    corpo = _sem_acento(t[:3000], ctx)
    if "ULTERIOR DELIBERA" in corpo or re.search(r"U[\._ ]?D\b", nome):
        tipo = "adiada_ud"
    elif "REMARCA" in nome or "REMARCA" in corpo[:600]:
        tipo = "remarcacao"
    elif "ADIAMENTO" in nome or "ADIAD" in corpo[:600]:
        tipo = "adiamento"
    elif "SUSPENS" in nome or "SUSPENS" in corpo[:600]:
        tipo = "suspensao"
    elif "REABERTURA" in nome or "REABERTURA" in corpo[:600]:
        tipo = "reabertura"
    else:
        tipo = "aviso"
    data, hora = ("", "") if tipo == "adiada_ud" else _data_hora_sessao(t)
    assinado = ""
    achados = list(RX_ASSINADO.finditer(t))
    if achados:
        a = achados[-1]
        mes = MESES.get(ctx.sem_acento(a.group(2)).lower()) or MESES.get(a.group(2).lower())
        if mes:
            assinado = f"{int(a.group(1)):02d}/{mes:02d}/{a.group(3)}"
    motivo = ""
    m = RX_MOTIVO.search(t)
    if m:
        motivo = re.split(r"\.?\s*MOTIVO\s+D", m.group(1), maxsplit=1, flags=re.I)[0].strip(" .;:-")
        if len(motivo) > 200:
            motivo = motivo[:197].rsplit(" ", 1)[0] + "..."
    return {"tipo": tipo, "data": data, "hora": hora, "assinado": assinado, "motivo": motivo}


def eh_aviso(nome, ctx):
    n = _sem_acento(nome, ctx)
    return "AVISO" in n and "ATASDEREGISTRO" not in n


def eh_notificacao(nome, ctx):
    n = _sem_acento(nome, ctx)
    return not eh_aviso(nome, ctx) and any(k in n for k in ("NOTIFICA", "RECURS", "JULGAMENTO", "ATA DA SESS", "ATA_DA_SESS"))


# Recurso de verdade (alguém recorreu), e não só o aviso de que existe prazo para recorrer
RX_RECURSO_ABERTO = re.compile(
    r"CONTRA\s*-?\s*R?RAZ|RECURSO\s+(?:ADMINISTRATIVO\s+)?INTERPOSTO|EMPRESA\s+RECORR(?:ENTE|IDA)|INTERPOS\w*\s+(?:O\s+|UM\s+)?RECURSO|"
    r"RECEBIMENTO\s+(?:DO|DE)\s+RECURSO|APRESENTOU\s+(?:AS\s+)?RAZOES|MANIFESTOU\s+(?:A\s+|SUA\s+)?INTEN")
# Prazo de recurso que terminou sem recurso
RX_RECURSO_ENCERRADO = re.compile(
    r"NAO\s+(?:APRESENTA\w*|RECEBIMENTO|HOUVE|FOI|FORAM|MANIFEST\w*)\s+.{0,40}?(?:RAZOES|RECURS|INTEN)|"
    r"SEM\s+(?:INTEN|RECURSO|MANIFESTA)|DESIST\w*\s+D[OA]\s+RECURSO|PRECLUS")
# Em mudança de data, a data nova vem depois destas palavras
RX_DATA_NOVA = re.compile(r"SERA\s+AGORA|NOVA\s+DATA|PASSA\w*\s+(?:A\s+SER|PARA)|REMARCAD\w*\s+PARA|ALTERAD\w*\s+PARA|TRANSFERID\w*\s+PARA")
RX_RECURSO_JULGADO = re.compile(
    r"JULGAMENTO\s+D[OE]S?\s+RECURSO|NEGAR\s+PROVIMENTO|DAR\s+PROVIMENTO|NEGO\s+PROVIMENTO|DOU\s+PROVIMENTO|"
    r"PROVIMENTO\s+(?:AO|DO)\s+RECURSO|IMPROCEDENTE\s+O\s+RECURSO|PROCEDENTE\s+O\s+RECURSO")
RX_REABERTURA = re.compile(
    r"REABE?R?TURA|CONTINUIDADE\s+D[AO]S?\s+(?:SESSAO|TRABALHOS|CERTAME|DISPUTA)|"
    r"RETOMADA\s+D[AO]S?\s+(?:SESSAO|TRABALHOS|CERTAME|DISPUTA)|MUDANCA\s+DE\s+(?:DATA|HORARIO)|NOVA\s+DATA")
RX_ASSUNTO = re.compile(r"ASSUNTO\s*:\s*(.{4,220}?)(?=\s+(?:O|A|Os|As)\s+(?:Agente|Presidente|EMPRESA|Comiss|Pregoeir)|\.\s|$)", re.I)


def ler_notificacao(texto, nome_arquivo, ctx):
    """Notificação: assunto, reabertura (com dia e hora) e situação de recurso."""
    t = re.sub(r"\s+", " ", texto or "")
    u = ctx.sem_acento(t).upper()
    assunto = ""
    m = RX_ASSUNTO.search(t)
    if m:
        assunto = m.group(1).strip(" .;:-–")
    elif "JULGAMENTO" in _sem_acento(nome_arquivo, ctx):
        assunto = re.sub(r"[_\-]+|\.pdf$", " ", nome_arquivo or "", flags=re.I).strip().title()
    if len(assunto) > 160:
        assunto = assunto[:157].rsplit(" ", 1)[0] + "..."

    reab_data = reab_hora = ""
    r = RX_REABERTURA.search(u)
    if r:
        inicio = r.start()
        nova = RX_DATA_NOVA.search(u, r.start(), r.start() + 700)
        if nova:
            inicio = nova.start()
        janela = t[inicio: inicio + 320]
        d = RX_DATA.search(janela)
        if d:
            reab_data = f"{int(d.group(1)):02d}/{int(d.group(2)):02d}/{d.group(3).replace(' ', '')}"
            h = RX_HORA.search(janela[d.end(): d.end() + 60].replace("-feira", ""))
            if h and int(h.group(1)) < 24:
                reab_hora = f"{int(h.group(1))}h{h.group(2)}" if h.group(2) and h.group(2) != "00" else f"{int(h.group(1))}h"

    if RX_RECURSO_JULGADO.search(u):
        recurso = "julgado"
    elif RX_RECURSO_ENCERRADO.search(u):
        recurso = "encerrado"
    elif RX_RECURSO_ABERTO.search(u):
        recurso = "aberto"
    else:
        recurso = ""
    nome_up = _sem_acento(nome_arquivo, ctx)
    if not recurso and "RECURS" in nome_up and "PRAZO" not in nome_up:
        recurso = "julgado" if "JULGAMENTO" in nome_up else "aberto"

    assinado = ""
    achados = list(RX_ASSINADO.finditer(t))
    if achados:
        a = achados[-1]
        mes = MESES.get(ctx.sem_acento(a.group(2)).lower())
        if mes:
            assinado = f"{int(a.group(1)):02d}/{mes:02d}/{a.group(3)}"
    return {"v": 3, "vn": 3, "tipo": "notificacao", "assunto": assunto, "reab_data": reab_data, "reab_hora": reab_hora,
            "reab_tipo": "reabertura" if re.search(r"REABE?R?TURA|CONTINUIDADE|RETOMADA", u) else "mudanca",
            "recurso": recurso, "assinado": assinado, "numero_doc": ctx.numero_no_texto(t)}


def notificacoes_da(item, cache, ctx):
    """Notificações já lidas desta licitação, da mais antiga para a mais nova."""
    alvo = ctx.numero_normal(item.get("numero"))
    lista = []
    for a in item.get("arquivos") or []:
        arq = a.get("directus_files_id") or {}
        reg = cache.get(arq.get("id") or "")
        if not reg or reg.get("tipo") != "notificacao" or reg.get("erro"):
            continue
        if reg.get("numero_doc") and alvo and reg["numero_doc"] != alvo:
            continue
        lista.append((arq.get("uploaded_on") or "", reg))
    lista.sort(key=lambda x: x[0])
    return [r for _, r in lista]


def situacao_pelas_notificacoes(item, cache, ctx, hoje):
    """
    (STATUS, data, hora) quando as notificações mostram reabertura ou recurso, senão None.
    Só vale para licitação ainda em andamento no portal.
    """
    st = ctx.sem_acento(item.get("status") or "").upper().strip()
    if st not in ("EM ANDAMENTO", "AGENDADA", "ADJUDICADO", ""):
        return None
    notifs = notificacoes_da(item, cache, ctx)
    reab = [n for n in notifs if n.get("reab_data")]
    ultima_reab = reab[-1] if reab else None
    depois = notifs[notifs.index(ultima_reab) + 1:] if ultima_reab else notifs
    # Em recurso só quando a notificação mais recente é a de um recurso apresentado:
    # qualquer notificação depois disso (julgamento, resultado, corpo clínico) encerra a fase.
    estado_recurso = depois[-1].get("recurso", "") if depois else ""
    if ultima_reab and _iso(ultima_reab["reab_data"]) >= hoje and ultima_reab.get("reab_tipo") == "reabertura":
        return "REABERTURA", ultima_reab["reab_data"], ultima_reab["reab_hora"]
    # e só por 30 dias depois dessa notificação (o portal às vezes esquece de fechar a licitação)
    recente = depois and _iso(depois[-1].get("assinado", "")) >= (
        datetime.strptime(hoje, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
    if estado_recurso == "aberto" and st != "AGENDADA" and recente:
        return "EM RECURSO", "", ""
    if ultima_reab:
        return "", ultima_reab["reab_data"], ultima_reab["reab_hora"]  # data da última sessão
    return None


# ------------------------------------------------------------------ montagem do arquivo

def _iso(data_br):
    try:
        return datetime.strptime(data_br, "%d/%m/%Y").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def buscar_todas(ctx):
    campos = ",".join([
        "id", "numero", "objeto", "modalidade", "status", "sessao", "processo",
        "arquivos.directus_files_id.id", "arquivos.directus_files_id.filename_download",
        "arquivos.directus_files_id.uploaded_on",
    ])
    qs = urllib.parse.urlencode({"limit": "-1", "sort[]": "-sessao", "fields": campos})
    return json.loads(ctx.baixar(f"{ctx.API}/items/licitacao?{qs}")).get("data", [])


def ler_pendentes(itens, cache, ctx):
    """Lê (até LIMITE_PDFS) os avisos e notificações que ainda não estão no cache."""
    pendentes = []
    for item in itens:  # já vem da sessão mais recente para a mais antiga
        for a in item.get("arquivos") or []:
            arq = a.get("directus_files_id") or {}
            uuid, nome = arq.get("id"), arq.get("filename_download") or ""
            reg = cache.get(uuid) or {}
            sem_data = reg.get("v") == 2 and not reg.get("data") and reg.get("tipo") != "adiada_ud"
            if uuid and eh_aviso(nome, ctx) and (reg.get("v") not in (2, 3) or sem_data):
                pendentes.append((uuid, nome, item.get("numero")))
            elif uuid and eh_notificacao(nome, ctx) and (reg.get("tipo") != "notificacao" or reg.get("vn") != 3):
                pendentes.append((uuid, nome, item.get("numero")))
    pendentes = list(dict.fromkeys(pendentes))[:LIMITE_PDFS]

    def ler(p):
        uuid, nome, numero = p
        try:
            texto = ctx.texto_pdf(uuid)
            if eh_notificacao(nome, ctx):
                return uuid, ler_notificacao(texto, nome, ctx)
            return uuid, ctx.ler_documento(texto, nome)
        except Exception as e:
            print(f"  não consegui ler {nome} de {numero} ({e})")
            return uuid, {"v": 3, "erro": True, "tipo": "notificacao" if eh_notificacao(nome, ctx) else ""}

    # 6 downloads ao mesmo tempo: rápido, sem sobrecarregar o portal
    with ThreadPoolExecutor(max_workers=6) as pool:
        for uuid, reg in pool.map(ler, pendentes):
            cache[uuid] = reg
    return len(pendentes)


def _hora_de(sessao):
    try:
        q = datetime.fromisoformat(sessao[:19])
    except (ValueError, TypeError):
        return "", ""
    return q.strftime("%d/%m/%Y"), (f"{q.hour}h{q.minute:02d}" if q.minute else f"{q.hour}h")


def _resumo_estado(item, data, hora, status_portal, sigla, numero, objeto):
    """O que o coletor lembra de cada licitação para comparar na próxima coleta."""
    arquivos = {}
    for a in item.get("arquivos") or []:
        arq = a.get("directus_files_id") or {}
        if arq.get("id"):
            arquivos[arq["id"]] = arq.get("filename_download") or "arquivo"
    bruto = re.sub(r"\s+", " ", item.get("objeto") or "").strip()
    return {
        "l": f"{sigla} {numero}".strip(), "d": data, "h": hora, "sp": status_portal,
        "o": objeto, "oh": hashlib.md5(bruto.encode("utf-8")).hexdigest()[:10], "f": arquivos,
    }


def _comparar(ant, novo):
    """Lista de mudanças entre duas coletas: [tipo, antes, depois]."""
    if not isinstance(ant, dict):  # formato antigo (só data e status)
        return []
    mud = []
    antes = f"{ant['d']} {ant['h']}".strip()
    depois = f"{novo['d']} {novo['h']}".strip()
    if antes != depois:
        mud.append(["data", antes or "sem data", depois or "sem data"])
    if ant["sp"] != novo["sp"]:
        mud.append(["situacao", ant["sp"] or "?", novo["sp"] or "?"])
    if ant["oh"] != novo["oh"]:
        mud.append(["objeto", ant["o"], novo["o"]])
    saiu = {u: n for u, n in ant["f"].items() if u not in novo["f"]}
    entrou = {u: n for u, n in novo["f"].items() if u not in ant["f"]}
    for u, n in list(entrou.items()):
        # mesmo nome, arquivo diferente: foi substituído
        velho = next((uv for uv, nv in saiu.items() if nv == n), None)
        if velho:
            mud.append(["arquivo_trocado", n, n, velho, u])
            saiu.pop(velho)
            entrou.pop(u)
    for u, n in saiu.items():
        mud.append(["arquivo_removido", n, "", u])
    for u, n in entrou.items():
        mud.append(["arquivo_novo", "", n, u])
    return mud


def gerar(ctx, cache, agora):
    raiz = ctx.RAIZ / "dados"
    itens = buscar_todas(ctx)
    lidos = ler_pendentes(itens, cache, ctx)

    # mudanças percebidas entre uma coleta e outra
    arq_estado, arq_mudancas = raiz / "estado.json", raiz / "mudancas.json"
    estado = json.loads(arq_estado.read_text(encoding="utf-8")) if arq_estado.exists() else {}
    mudancas = json.loads(arq_mudancas.read_text(encoding="utf-8")) if arq_mudancas.exists() else {}
    # formato antigo das mudanças ([quando, antes, depois]) não tinha tipo: descarta
    mudancas = {k: [m for m in v if len(m) >= 4] for k, v in mudancas.items()}
    mudancas = {k: v for k, v in mudancas.items() if v}
    novo_estado = {}
    quando = agora.strftime("%d/%m/%Y %H:%M")

    saida, faltam = [], 0
    for item in itens:
        sigla = sigla_de(item.get("modalidade"), ctx)
        numero = re.sub(r"\s+", "", item.get("numero") or "")
        data, hora = _hora_de(item.get("sessao") or "")
        status_portal = (item.get("status") or "").strip()
        st = ctx.sem_acento(status_portal).upper()
        status = "REVOGADA" if st in ctx.STATUS_FORA else ctx.MAPA_STATUS.get(st, st)
        chave = str(item.get("id"))
        objeto = resumir_objeto(item.get("objeto"))

        atual = _resumo_estado(item, data, hora, status_portal, sigla, numero, objeto)
        for m in _comparar(estado.get(chave), atual):
            mudancas.setdefault(chave, []).append([quando] + m)
        novo_estado[chave] = atual
        alvo = ctx.numero_normal(numero)
        eventos, agentes = [], []
        for pos, a in enumerate(item.get("arquivos") or []):
            arq = a.get("directus_files_id") or {}
            nome = arq.get("filename_download")
            reg = cache.get(arq.get("id") or "")
            aviso, notif = eh_aviso(nome, ctx), eh_notificacao(nome, ctx)
            if not arq.get("id") or not (aviso or notif):
                continue
            if not reg or reg.get("v") not in (2, 3) or (notif and reg.get("tipo") != "notificacao"):
                faltam += 1
                continue
            if reg.get("erro") or (reg.get("numero_doc") and alvo and reg["numero_doc"] != alvo):
                continue
            # dia do documento: o da assinatura; se não achou, o dia em que subiu no portal
            dia = reg.get("assinado") or _hora_de((arq.get("uploaded_on") or "")[:19])[0]
            ordem = (arq.get("uploaded_on") or "", pos)
            if notif:
                sessao = f"{reg['reab_data']} {reg['reab_hora']}".strip()
                eventos.append([dia, "notificacao", sessao, reg.get("assunto", ""), arq["id"], reg.get("recurso", ""), ordem])
                continue
            if reg.get("agente"):
                agentes.append(ctx.nome_curto(reg["agente"]))
            sessao = f"{reg['data']} {reg['hora']}".strip()
            eventos.append([dia, reg["tipo"], sessao, reg.get("motivo", ""), arq["id"], "", ordem])
        eventos.sort(key=lambda e: (_iso(e[0]) or "9", e[6]))
        for e in eventos:
            e.pop()
            if not e[5]:
                e.pop()

        extra = situacao_pelas_notificacoes(item, cache, ctx, agora.strftime("%Y-%m-%d"))
        if extra:
            status = extra[0] or status
            if extra[1]:
                data, hora = extra[1], extra[2]

        saida.append({
            "i": item.get("id"),
            "l": f"{sigla} {numero}".strip(),
            "m": item.get("modalidade") or "",
            "d": data, "h": hora,
            "s": status, "sp": status_portal,
            "o": objeto,
            "a": agentes[-1] if agentes else "",
            "p": (item.get("processo") or "").strip(),
            "e": eventos,
            "x": mudancas.get(chave, []),
        })

    # Licitações que sumiram do portal (excluídas). Proteção: se a API devolveu bem
    # menos do que da última vez, é falha do portal, não exclusão, então não marca nada.
    if estado and len(itens) >= 0.9 * len(estado):
        for chave, ant in estado.items():
            if chave in novo_estado or not isinstance(ant, dict):
                continue
            if not ant.get("excluida"):
                mudancas.setdefault(chave, []).append([quando, "excluida", ant["l"], ""])
            novo_estado[chave] = dict(ant, excluida=ant.get("excluida") or quando)
    for chave, ant in novo_estado.items():
        if ant.get("excluida"):
            saida.append({
                "i": int(chave) if chave.isdigit() else chave, "l": ant["l"], "m": "",
                "d": ant["d"], "h": ant["h"], "s": "EXCLUÍDA", "sp": "Excluída do portal em " + ant["excluida"],
                "o": ant["o"], "a": "", "p": "", "e": [], "x": mudancas.get(chave, []),
            })

    raiz.mkdir(parents=True, exist_ok=True)
    # sem data/hora de geração aqui dentro: o arquivo só muda quando o portal muda
    (raiz / "arquivo.json").write_text(json.dumps({
        "total": len(saida),
        "avisos_por_ler": faltam,
        "licitacoes": saida,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    arq_estado.write_text(json.dumps(novo_estado, ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    arq_mudancas.write_text(json.dumps(mudancas, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"Arquivo histórico: {len(saida)} licitações, {lidos} avisos lidos agora, {faltam} ainda por ler")
