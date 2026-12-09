"""
Resumo do OBJETO para o painel: o que está sendo contratado E para onde.

O portal escreve objetos longos, quase sempre assim:
  "Contratação de empresa especializada na prestação de serviços médicos em
   Clínica Médica, para atender a demanda do Hospital Presidente Vargas,
   administrada pela EMSERH."
O painel mostra:
  "SERVIÇOS MÉDICOS EM CLÍNICA MÉDICA PARA O HOSPITAL PRESIDENTE VARGAS"

Regras:
- a unidade (hospital, policlínica, UPA, centro de hemodiálise...) nunca é cortada;
- o texto cabe em cerca de 3 linhas da coluna (LIMITE caracteres);
- quando precisa encurtar, tira primeiro o que é detalhe (parênteses, "com
  fornecimento de...", "incluindo...") e nunca termina com reticências no meio da frase.
"""

import re

LIMITE = 125

# Começo de nome de unidade, com o artigo que ela pede ("para O hospital", "para A policlínica")
UNIDADES = [
    (r"hospita(?:l|is)\b(?!\s*e\s+ambulatoria)", "O"),
    (r"policl[ií]nicas?\b", "A"),
    (r"upas?\b", "A"),
    (r"unidade de pronto atendimento", "A"),
    (r"centro de hemodi[aá]lise", "O"),
    (r"centro especializado", "O"),
    (r"centro de hematologia", "O"),
    (r"centro de assist[eê]ncia", "O"),
    (r"central de regula[cç][aã]o", "A"),
    (r"hemon[uú]cleos?b", "O"),
    (r"maternidade", "A"),
    (r"n[uú]cleo de hemoterapia", "O"),
    (r"hemocentro", "O"),
    (r"hemomar\b", "O"),
    (r"institui[cç][aã]o de longa perman[eê]ncia", "A"),
    (r"solar do outono", "O"),
    (r"central estadual", "A"),
    (r"casa de apoio", "A"),
    (r"sede administrativa", "A"),
    (r"sede e anexos", "A"),
    (r"cahosp\b", "A"),
]
RX_UNIDADE = re.compile(r"\b(?:" + "|".join(p for p, _ in UNIDADES) + r")", re.I)

# Onde termina o nome da unidade
RX_FIM_UNIDADE = re.compile(
    r"\s*(?:,|(?<![Dd]r)(?<![Dd]ra)(?<![Dd]rª)(?<![Nn]º)\.(?:\s|$)|;|\(|\s+administrad|\s+gerid|\s+gerenciad|\s+unidades?\s+de\s+sa[uú]de"
    r"|\s+localizad|\s+de acordo|\s+conforme|\s+pelo per[ií]odo|\s+com\s|\s+atrav[eé]s|$)",
    re.I,
)

# Onde começa a parte "para onde" (fica entre o serviço e a unidade)
RX_DESTINO = re.compile(
    r",?\s*(?:(?:para|visando|a fim de)\s+(?:o\s+)?(?:atender|atendimento|suprir)\b"
    r"|para\s+(?:o|a|os|as)\s+(?=\S)"
    r"|visando\s+(?:o\s+)?(?:fornecimento|atendimento)\b"
    r"|(?<!\w)(?:à|às|ao|aos)\s+(?=unidade|estabelecimento|hospital|policl|upa|centro|sede)"
    r"|\bn[oa]s?\s+(?=unidade|estabelecimento|hospital|policl|upa|centro|sede|maternidade)"
    r"|,\s*(?:d[oa]s?)\s+(?=hospital|policl|upa)"
    r"|\s+atender\s+a\s+demanda)",
    re.I,
)

RX_GERAL = [
    (re.compile(r"unidades?\s+(?:administrativas|hospitalar(?:es)?|de\s+sa[uú]de|assistenciais|administradas|geridas|gerenciadas)"
                r"|estabelecimentos\s+assistenciais", re.I), "AS UNIDADES DA EMSERH"),
    (re.compile(r"sede\b", re.I), "A SEDE DA EMSERH"),
    (re.compile(r"servidores\s+p[uú]blicos", re.I), "OS SERVIDORES PÚBLICOS ESTADUAIS"),
]

# Começos repetitivos, tirados um a um
PREFIXOS = [
    r"c?ontrata[cç][aã]o( emergencial)?( de| da| do)?",
    r"empresas?(\(s\))? especializadas?(\(s\))?( no ramo de| em| na| no| para| para a| para o)?",
    r"empresas?(\(s\))?( para| para a| para o)?",
    r"registro de pre[cç]os?( para)?",
    r"presta[cç][aã]o( de| dos)?",
    r"(na|no|para|em|de|da|do|a|o|os|as)",
]
RX_PREFIXOS = [re.compile(r"^" + p + r"[\s,:]+", re.I) for p in PREFIXOS]

# "Serviços médicos em" é tirado só se faltar espaço (e se o que sobra não for vago)
RX_MEDICO = re.compile(
    r"^servi[cç]os?\s+(?:m[eé]dicos?|de\s+sa[uú]de)(?:\s+ambulatoria(?:l|is))?\s+(?:em|de|na|no)\s+", re.I
)
VAGOS = {"ROTINA", "PLANTAO", "PLANTÃO", "SOBREAVISO", "REGIME DE PLANTAO", "REGIME DE PLANTÃO"}

# Pedaços que são detalhe e podem sair quando falta espaço (do mais dispensável ao menos)
RX_DETALHES = [
    re.compile(r",?\s*(?:incluindo|de\s+classifica[cç][aã]o|dos\s+sistemas|na\s+forma|necess[aá]ri|englobando|abrangendo|contemplando|com\s+fornecimento|com\s+disponibiliza|"
               r"com\s+equipamentos?|com\s+suporte|com\s+m[eé]dicos|com\s+m[aã]o|em\s+regime\s+de\s+comodato|"
               r"para\s+(?:a\s+)?realiza|sob\s+demanda|pelo\s+per[ií]odo|de\s+acordo|conforme|tipo:\s*diversos).*$", re.I),
    re.compile(r",?\s*(?:com|em\s+regime)\s.*$", re.I),
]


def _limpa(t):
    return re.sub(r"\s+", " ", t or "").strip(" .,;:-–")


def achar_unidade(texto):
    """Devolve (onde começa a parte 'para onde', 'O HOSPITAL X' ou similar) ou (None, '')."""
    achados = list(RX_UNIDADE.finditer(texto))
    # ignora "hospitalar(es)" e unidades citadas antes do serviço (raro)
    for m in achados:
        inicio = m.start()
        resto = texto[inicio:]
        fim = RX_FIM_UNIDADE.search(resto, m.end() - inicio)
        nome = _limpa(resto[: fim.start()] if fim else resto)
        # lista "Hospital A e Hospital B": mantém o " e " seguido de outra unidade
        if fim and resto[fim.start():].lstrip().startswith(","):
            depois = resto[fim.end():]
            seguintes = RX_UNIDADE.match(depois.lstrip())
            if seguintes:
                total = len(RX_UNIDADE.findall(resto[:400]))
                if total >= 3:
                    nome = "DIVERSAS UNIDADES"
        if len(nome) < 4:
            continue
        artigo = next((a for p, a in UNIDADES if re.match(p, nome, re.I)), "O")
        if nome.upper().startswith(("HOSPITAIS", "POLICLÍNICAS", "POLICLINICAS", "UPAS")):
            artigo += "S"
        if nome == "DIVERSAS UNIDADES":
            artigo = "AS"
        # onde a frase de destino começa: último "para atender/visando/à..." antes da unidade
        corte = inicio
        # (o mais perto da unidade: "para o fornecimento de TVs, visando atender a Sede"
        #  corta em "visando", não em "para o fornecimento")
        for d in RX_DESTINO.finditer(texto, 0, inicio + 1):
            if inicio - d.start() <= 160:
                corte = d.start()
        if corte > 0 and len(_limpa(texto[:corte])) > 3:
            return corte, f"{artigo} {nome}"
    # sem unidade com nome: "unidades hospitalares da EMSERH", "sede"
    d = None
    for d in RX_DESTINO.finditer(texto):
        resto = texto[d.start():]
        for rx, rotulo in RX_GERAL:
            if rx.search(resto[:160]):
                return d.start(), rotulo
    return None, ""


def tirar_prefixos(t):
    mudou = True
    while mudou:
        mudou = False
        for rx in RX_PREFIXOS:
            novo = rx.sub("", t, count=1)
            if novo != t and len(novo) > 3:
                t, mudou = novo, True
    return t


def montar(servico, destino):
    servico = _limpa(servico)
    return f"{servico} PARA {destino}" if destino else servico


def resumir_objeto(objeto):
    texto = re.sub(r"\s+", " ", objeto or "").strip()
    texto = texto.replace("demandada ", "demanda da ")  # erro comum de digitação no portal
    corte, destino = achar_unidade(texto)
    servico = texto[:corte] if corte is not None else texto
    servico = tirar_prefixos(_limpa(servico))
    servico = _limpa(re.sub(r"(\s+para(\s+uso)?)+$", "", servico, flags=re.I))
    if corte is None:
        # sem unidade: a finalidade ("para atender as programações...") é o que sai primeiro
        curto = re.split(r",?\s+(?:para\s+)+(?:atender|suprir|uso)\b", servico, maxsplit=1, flags=re.I)[0]
        if len(_limpa(curto)) >= 12:
            servico = _limpa(curto)
    # "..., visando o fornecimento de refeições" repete o serviço: sai
    servico = _limpa(re.sub(r",?\s*visando\b.*$", "", servico, flags=re.I)) or servico
    # ", para realização de consultas, cirurgias..." é detalhe do serviço médico
    servico = _limpa(re.sub(r",\s*para\s+(?:a\s+)?realiza[cç][aã]o\b.*$", "", servico, flags=re.I))
    destino = _limpa(destino).upper()
    servico = servico.upper()

    if len(montar(servico, destino)) > LIMITE:
        servico = _limpa(re.sub(r"\s*\([^)]*\)", "", servico))
    prefixo_medico = ""
    if len(montar(servico, destino)) > LIMITE:
        sem_medico = RX_MEDICO.sub("", servico)
        if sem_medico != servico and sem_medico not in VAGOS:
            prefixo_medico = servico[: len(servico) - len(sem_medico)]
            servico = sem_medico
    for rx in RX_DETALHES:
        if len(montar(servico, destino)) <= LIMITE:
            break
        m = rx.search(servico, 20)
        if m:
            servico = _limpa(servico[: m.start()])
    if len(montar(servico, destino)) > LIMITE:
        destino = _limpa(re.sub(r"\s*[-–]\s*MA$", "", destino))
    if len(montar(servico, destino)) > LIMITE and "," in servico[20:]:
        # corta na primeira vírgula: "LIMPEZA, CONSERVAÇÃO E HIGIENIZAÇÃO" vira "LIMPEZA",
        # que é completo, em vez de "LIMPEZA, CONSERVAÇÃO", que parece cortado.
        # Sem unidade e sobrando pouco, prefere o corte por palavra lá embaixo.
        candidato = _limpa(re.sub(r"\s+[-–]\s+\S+$", "", servico[: servico.index(",", 20)]))
        if len(candidato) >= 40 or destino:
            servico = candidato
    if len(montar(servico, destino)) > LIMITE:
        # último recurso: corta em palavra inteira, sem deixar preposição solta no fim
        espaco = max(20, LIMITE - len(destino) - 6)
        servico = servico[:espaco].rsplit(" ", 1)[0]
        servico = re.sub(r"\s+(DE|DA|DO|DAS|DOS|E|EM|NA|NO|COM|PARA|A|O)$", "", servico)
        # lista cortada no último item ("..., 02 AUDITORIAS ANUAIS E 01 AUDITORIA"): tira o item pela metade
        if servico.rfind(" E ") > 40:
            servico = servico[: servico.rfind(" E ")]
    # devolve o "SERVIÇOS MÉDICOS EM" se, no fim, ele couber
    if prefixo_medico and len(montar(prefixo_medico + servico, destino)) <= LIMITE:
        servico = prefixo_medico + servico
    return montar(servico, destino)
