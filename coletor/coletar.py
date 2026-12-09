"""
Coletor do Painel de Licitações EMSERH.

Lê as licitações direto da API pública do portal da EMSERH
(https://dash.emserh.ma.gov.br/items/licitacao), descobre o agente de licitação
pela assinatura do Aviso de Licitação (PDF de 1 página) e grava
dados/licitacoes.json no mesmo formato que a planilha antiga entregava ao painel:
LICITACAO, DATA, HORA, AGENTE, STATUS, OBJETO.

Roda sozinho no GitHub Actions 21 vezes por dia (horário de Brasília):
de meia em meia hora das 8h às 18h (menos 12h30), e às 19h.
Também pode ser rodado à mão:  python coletor/coletar.py
"""

import io
import json
import logging
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pypdf import PdfReader

import historico
from objeto import resumir_objeto

logging.getLogger("pypdf").setLevel(logging.ERROR)

API = "https://dash.emserh.ma.gov.br"
RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "licitacoes.json"
META = RAIZ / "dados" / "status.json"
CACHE = RAIZ / "dados" / "agentes_cache.json"

FUSO = timezone(timedelta(hours=-3))  # Brasília, sem horário de verão
DIAS_PASSADOS = 10       # mostra sessões que aconteceram até 10 dias atrás
DIAS_ADIADAS = 60        # adiadas continuam aparecendo por até 60 dias
SEM_AGENTE = "A CONFIRMAR"

# Status do portal -> status que o painel entende (cores e páginas)
MAPA_STATUS = {
    "AGENDADA": "AGENDADA",
    "ADIADO ATE ULTERIOR DELIBERACAO": "ADIADA",
    "ADIADA": "ADIADA",
    "ADIADO": "ADIADA",
    "SUSPENSA": "ADIADA",
    "SUSPENSO": "ADIADA",
    "EM RECURSO": "EM RECURSO",
    "REABERTURA": "REABERTURA",
    "REABERTA": "REABERTURA",
    "EM ANDAMENTO": "REALIZADA",
    "ADJUDICADO": "REALIZADA",
    "HOMOLOGADO": "REALIZADA",
    "FRACASSADO": "REALIZADA",
    "DESERTO": "REALIZADA",
}
STATUS_FORA = {"REVOGADO", "REVOGADA", "ANULADO", "ANULADA", "CANCELADO", "CANCELADA"}


def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def baixar(url, tentativas=4):
    for i in range(tentativas):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "painel-licitacoes/1.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except Exception as e:  # rede instável: espera 2, 4, 8 s
            if i == tentativas - 1:
                raise
            print(f"  tentativa {i + 1} falhou ({e}), repetindo...")
            time.sleep(2 ** (i + 1))


def buscar_licitacoes(desde):
    campos = ",".join([
        "id", "numero", "objeto", "modalidade", "status", "sessao", "date_updated",
        "arquivos.directus_files_id.id", "arquivos.directus_files_id.filename_download",
        "arquivos.directus_files_id.uploaded_on",
    ])
    # A API entrega tudo de uma vez (limit=-1, sem páginas). O filtro pede:
    # sessão recente/futura OU qualquer licitação mexida recentemente no portal,
    # mesmo que seja antiga (ex.: uma de 2024 remarcada ou adiada agora).
    filtro = {"_or": [{"sessao": {"_gte": desde}}, {"date_updated": {"_gte": desde}}]}
    qs = urllib.parse.urlencode({
        "limit": "-1",
        "sort[]": "sessao",
        "fields": campos,
        "filter": json.dumps(filtro),
    })
    dados = json.loads(baixar(f"{API}/items/licitacao?{qs}"))
    return dados.get("data", [])


def texto_pdf(uuid, ultimas_paginas=None):
    leitor = PdfReader(io.BytesIO(baixar(f"{API}/assets/{uuid}")))
    paginas = leitor.pages
    if ultimas_paginas:
        paginas = paginas[-ultimas_paginas:]
    return "\n".join((p.extract_text() or "") for p in paginas)


RX_ASSINATURA = re.compile(
    r"([A-ZÀ-Ýa-zà-ý][A-ZÀ-Ýa-zà-ý'\.]+(?:[ \t]+[A-ZÀ-Ýa-zà-ý'\.]+){1,7})[ \t]*\n\s*"
    r"(?:Agente\s+de\s+(?:Licita|Contrata)|Pregoeir)",
    re.I,
)


def agente_no_texto(texto):
    """Nome que aparece logo acima de 'Agente de Licitação' (bloco de assinatura)."""
    achados = [m.group(1).strip() for m in RX_ASSINATURA.finditer(texto)]
    for nome in reversed(achados):  # a assinatura fica no fim do documento
        limpo = sem_acento(nome).upper()
        if any(p in limpo for p in ("EMSERH", "MATRICULA", "SAO LUIS", "PORTARIA", "ATRAVES")):
            continue
        return nome
    return ""


def numero_no_texto(texto):
    m = re.search(r"N[º°o]\.?\s*(\d{1,4})\s*/\s*(\d{4})", texto)
    return f"{int(m.group(1))}/{m.group(2)}" if m else ""


def numero_normal(numero):
    m = re.search(r"(\d{1,4})\s*/\s*(\d{2,4})", numero or "")
    if not m:
        return ""
    ano = m.group(2) if len(m.group(2)) == 4 else "20" + m.group(2)
    return f"{int(m.group(1))}/{ano}"


def nome_curto(nome):
    """'Maiane Rodrigues Castro Lobão' -> 'MAIANE LOBÃO' (cabe na coluna do painel)."""
    partes = [p for p in nome.split() if p.lower() not in ("de", "da", "do", "dos", "das", "e")]
    if not partes:
        return ""
    curto = partes[0] if len(partes) == 1 else f"{partes[0]} {partes[-1]}"
    return curto.upper()


def descobrir_agente(item, cache):
    arquivos = [a["directus_files_id"] for a in (item.get("arquivos") or []) if a.get("directus_files_id")]
    avisos = [a for a in arquivos if "AVISO" in sem_acento(a.get("filename_download", "")).upper()]
    editais = [a for a in arquivos if "EDITAL" in sem_acento(a.get("filename_download", "")).upper()]
    alvo = numero_normal(item.get("numero"))

    # Aviso primeiro (1 página, assinatura no fim). Edital como reserva (últimas páginas).
    for arq, ultimas in [(a, None) for a in reversed(avisos)] + [(e, 4) for e in editais]:
        uuid = arq["id"]
        if uuid in cache:
            registro = cache[uuid]
        else:
            try:
                texto = texto_pdf(uuid, ultimas)
            except Exception as e:
                print(f"  {item.get('numero')}: não consegui ler {arq.get('filename_download')} ({e})")
                continue
            # Mesmo número no documento? (o portal às vezes anexa o PDF de outra licitação)
            if ultimas is None:
                registro = ler_documento(texto, arq.get("filename_download"))
            else:
                registro = {"agente": agente_no_texto(texto), "numero_doc": numero_no_texto(texto)}
            cache[uuid] = registro
        if registro.get("numero_doc") and alvo and registro["numero_doc"] != alvo:
            continue
        if registro.get("agente"):
            return nome_curto(registro["agente"])
    return SEM_AGENTE


def ler_documento(texto, nome_arquivo):
    """Aviso lido uma vez só: agente, número e a parte da linha do tempo (data, tipo, motivo)."""
    registro = historico.ler_aviso(texto, nome_arquivo, sys.modules[__name__])
    registro.update(v=3, agente=agente_no_texto(texto), numero_doc=numero_no_texto(texto))
    return registro


def parecidos(a, b):
    """Diferem por no máximo 2 letras (erro de digitação no PDF, ex.: BIZERRRA x BIZERRA)."""
    if abs(len(a) - len(b)) > 2:
        return False
    ant = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        atual = [i]
        for j, cb in enumerate(b, 1):
            atual.append(min(ant[j] + 1, atual[j - 1] + 1, ant[j - 1] + (ca != cb)))
        ant = atual
    return ant[-1] <= 2


def unificar_grafias(linhas):
    """Mesmo agente escrito de jeitos diferentes em PDFs diferentes vira uma grafia só (a mais usada)."""
    contagem = {}
    for l in linhas:
        if l["AGENTE"] != SEM_AGENTE:
            contagem[l["AGENTE"]] = contagem.get(l["AGENTE"], 0) + 1
    nomes = sorted(contagem, key=lambda n: -contagem[n])
    troca = {}
    for i, raro in enumerate(nomes):
        for comum in nomes[:i]:
            if comum not in troca and raro.split()[0] == comum.split()[0] and parecidos(raro, comum):
                troca[raro] = comum
                break
    for l in linhas:
        l["AGENTE"] = troca.get(l["AGENTE"], l["AGENTE"])


def converter(item, cache, hoje=""):
    status_portal = sem_acento(item.get("status") or "").upper().strip()
    if status_portal in STATUS_FORA:
        return None
    status = MAPA_STATUS.get(status_portal, status_portal or "AGENDADA")

    modalidade = sem_acento(item.get("modalidade") or "").upper()
    sigla = "LE" if "ELETRON" in modalidade else "LP" if "PRESENC" in modalidade else ""
    if not sigla:
        return None  # dispensa, credenciamento etc. não entram no painel

    numero = re.sub(r"\s+", "", item.get("numero") or "")
    sessao = item.get("sessao") or ""
    try:
        quando = datetime.fromisoformat(sessao[:19])
    except ValueError:
        return None
    hora = f"{quando.hour}h{quando.minute:02d}" if quando.minute else f"{quando.hour}h"
    data = quando.strftime("%d/%m/%Y")

    # Notificações do portal: reabertura marcada (nova sessão) ou recurso em andamento
    extra = historico.situacao_pelas_notificacoes(item, cache, sys.modules[__name__], hoje)
    if extra:
        status = extra[0] or status
        if extra[1]:
            data, hora = extra[1], extra[2] or hora
            d, m, a = data.split("/")
            h = re.match(r"(\d+)h(\d*)", hora or "")
            sessao = f"{a}-{m}-{d}T{int(h.group(1)) if h else 0:02d}:{int(h.group(2) or 0) if h else 0:02d}:00"

    return {
        "LICITACAO": f"{sigla} {numero}",
        "DATA": data,
        "HORA": hora,
        "AGENTE": descobrir_agente(item, cache),
        "STATUS": status,
        "OBJETO": resumir_objeto(item.get("objeto")),
        "_id": item.get("id"),
        "_sessao": sessao,
    }


def main():
    agora = datetime.now(FUSO)
    desde = (agora - timedelta(days=DIAS_ADIADAS)).strftime("%Y-%m-%d")
    corte_normal = (agora - timedelta(days=DIAS_PASSADOS)).replace(tzinfo=None)

    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    itens = buscar_licitacoes(desde)
    print(f"{len(itens)} licitações com sessão ou alteração no portal desde {desde}")
    # lê primeiro as notificações e avisos novos destas (reabertura, recurso, agente)
    historico.ler_pendentes(itens, cache, sys.modules[__name__])
    hoje = agora.strftime("%Y-%m-%d")
    recente = (agora - timedelta(days=20)).strftime("%Y-%m-%d")

    linhas = []
    for item in itens:
        linha = converter(item, cache, hoje)
        if not linha:
            continue
        quando = datetime.fromisoformat(linha["_sessao"][:19])
        if quando < corte_normal:
            # Sessão já passou: só continua no painel se está ADIADA
            # e foi marcada/mexida nos últimos DIAS_ADIADAS dias.
            # EM RECURSO continua enquanto o portal mexeu nela nos últimos 20 dias.
            mexida = (item.get("date_updated") or "")[:10] >= desde
            em_recurso = linha["STATUS"] == "EM RECURSO" and (item.get("date_updated") or "")[:10] >= recente
            adiada = linha["STATUS"] == "ADIADA" and (mexida or linha["_sessao"][:10] >= desde)
            if not (em_recurso or adiada):
                continue
        linhas.append(linha)

    linhas.sort(key=lambda l: l["_sessao"])
    for l in linhas:
        l.pop("_sessao")
    unificar_grafias(linhas)

    if not linhas:
        # Nunca sobrescreve o painel com lista vazia: mantém a última boa
        print("Nenhuma licitação retornada. Mantendo o arquivo anterior.")
        sys.exit(1)

    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    SAIDA.write_text(json.dumps(linhas, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        # Pesquisa de licitações antigas e mudanças de data/hora (nunca derruba o painel)
        historico.gerar(sys.modules[__name__], cache, agora)
    except Exception as e:
        print(f"Arquivo histórico não foi gerado desta vez ({e})")
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    META.write_text(json.dumps({
        "atualizado_em": agora.strftime("%d/%m/%Y %H:%M"),
        "fonte": f"{API}/items/licitacao",
        "total": len(linhas),
        "sem_agente": sum(1 for l in linhas if l["AGENTE"] == SEM_AGENTE),
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"Gravadas {len(linhas)} licitações em {SAIDA.relative_to(RAIZ)}")
    for l in linhas:
        print(f"  {l['LICITACAO']:<14} {l['DATA']} {l['HORA']:<6} {l['STATUS']:<11} {l['AGENTE']:<20} {l['OBJETO'][:60]}")


if __name__ == "__main__":
    main()
