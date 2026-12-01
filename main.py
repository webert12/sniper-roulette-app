import asyncio
from typing import List, Dict, Set
from collections import Counter, OrderedDict
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Body, Header, HTTPException
from fastapi.responses import HTMLResponse
from math import sqrt, log
from datetime import datetime, timezone

app = FastAPI(title="Sniper Roulette Engine - Auto Dynamic Strategy")

# ==========================================
# 1. RACETRACK EUROPEIA E VIZINHOS
# ==========================================
RACETRACK_EUROPEIA = [
    0, 32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10,
    5, 24, 16, 33, 1, 20, 14, 31, 9, 22, 18, 29, 7, 28, 12, 35, 3, 26
]

def obter_vizinhos_racetrack(numero: int, raio: int = 3) -> List[int]:
    if numero not in RACETRACK_EUROPEIA:
        return []
    idx = RACETRACK_EUROPEIA.index(numero)
    tamanho = len(RACETRACK_EUROPEIA)
    vizinhos = []
    for i in range(-raio, raio + 1):
        novo_idx = (idx + i) % tamanho
        vizinhos.append(RACETRACK_EUROPEIA[novo_idx])
    return vizinhos

# ==========================================
# 2. FAMÍLIAS DE ESTRATÉGIAS DIVIDIDAS
# ==========================================
ESTRATEGIAS: Dict[str, Dict[int, List[int]]] = {
    "Estratégia dos Terminais do Zero / Voisins (0, 10, 20, 30)": {
        0: [20, 30, 10], 8: [30, 0, 20], 10: [0, 20, 30], 11: [30, 0, 20],
        20: [17, 7, 20], 23: [0, 10, 30], 26: [0, 10, 30], 30: [0, 20, 30], 32: [0, 10, 20]
    },
    "Estratégia do 3, 15, 25 e 33 (Família Ímpar Baixa)": {
        3: [3, 33], 5: [25, 15, 35], 12: [33, 15], 15: [9, 5, 35],
        16: [3, 33], 24: [35, 15, 25], 33: [3, 33], 35: [3, 33, 15]
    },
    "Estratégia do 7, 17 e 20 (Setor Orphelins/Tier)": {
        1: [17, 7], 6: [20, 17, 7], 7: [7, 17, 20], 13: [20, 7], 14: [17, 7],
        17: [17, 20, 7], 27: [17, 7, 20], 28: [7, 17, 20], 29: [7, 17, 20], 34: [7, 20]
    },
    "Estratégia do 2 e 22 (Duplas Espelhadas)": {
        2: [2, 22], 18: [2, 22], 21: [2, 22], 22: [2, 22], 25: [20, 22]
    },
    "Estratégia do 9 e 19 (Terminais de 9)": {
        4: [21, 9], 9: [9, 19], 19: [19, 9], 31: [9, 19]
    }
}

historico_rodadas: List[int] = []
placar_geral = {"greens": 0, "reds": 0}
ultimos_alvos_cobertura: Set[int] = set()
ultimo_alerta = None
rodadas_desde_alerta = 999

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        async def enviar(connection):
            try:
                await asyncio.wait_for(connection.send_json(message), timeout=2)
            except Exception:
                self.disconnect(connection)
        await asyncio.gather(*(enviar(c) for c in list(self.active_connections)))

manager = ConnectionManager()
# Idempotencia limitada ao processo atual. Nao equivale a um ID oficial de rodada.
recebidos = OrderedDict()
lotes_recebidos = OrderedDict()
MAX_IDS = 4096

# ==========================================
# 3. MOTOR DE BACKTEST AUTOMÁTICO (100 RODADAS)
# ==========================================
def avaliar_estratégia(nome_estratégia: str, matriz: Dict[int, List[int]], historico: List[int]) -> dict:
    wins = 0
    losses = 0
    total = 0
    custo = 0
    esperado = 0.0
    
    # Avalia do número mais antigo para o mais recente no histórico (até 100 rodadas)
    sub_hist = list(reversed(historico[:100]))
    for i in range(len(sub_hist) - 1):
        num_atual = sub_hist[i]
        num_proximo = sub_hist[i+1]
        
        alvos = matriz.get(num_atual, [])
        if alvos:
            cobertura = set()
            for a in alvos:
                cobertura.update(obter_vizinhos_racetrack(a, raio=3))
            
            total += 1
            custo += len(cobertura)
            esperado += len(cobertura)/37
            if num_proximo in cobertura:
                wins += 1
            else:
                losses += 1
                
    taxa_win = round((wins / total * 100), 1) if total > 0 else 0.0
    return {
        "nome": nome_estratégia,
        "wins": wins,
        "losses": losses,
        "total": total,
        "assertividade": taxa_win,
        "chance_teorica": round(100*esperado/total, 1) if total else None,
        "saldo_unidades": 36*wins-custo,
        "roi_percentual": round(100*(36*wins-custo)/custo, 2) if custo else None
    }

def estatisticas(hist):
    from collections import Counter
    h = list(reversed(hist))
    freq = {str(w): dict(Counter(h[-w:])) for w in (10,20,50,100)}
    trans = Counter(zip(h,h[1:]))
    return {"frequencias": freq, "terminais": dict(Counter(n%10 for n in h)),
            "repeticoes": sum(a==b for a,b in zip(h,h[1:])),
            "transicoes": [{"de":a,"para":b,"total":v} for (a,b),v in trans.most_common(10)],
            "zonas": [{"centro":n,"total":sum(x in obter_vizinhos_racetrack(n,2) for x in h)} for n in RACETRACK_EUROPEIA],
            "amostra":len(h)}

def auditoria_confluencias(hist):
    """Auditoria cronológica descritiva, sem recomendar apostas futuras."""
    from collections import Counter
    from random import Random
    from functools import lru_cache
    h = list(reversed(hist[:100]))
    def medir(seq):
        grupos = {k:[0,0] for k in range(5)}
        for i in range(20,len(seq)):
            anterior=seq[:i]; recente=anterior[-20:]; n=anterior[-1]
            f=Counter(recente); t=Counter(x%10 for x in recente)
            zona=set(obter_vizinhos_racetrack(n,2))
            trans=[b for a,b in zip(anterior[:-1],anterior[1:]) if a==n]
            c=sum((f[n]>=2,t[n%10]>=3,sum(x in zona for x in recente)>=5,trans.count(n)>=1))
            grupos[c][0]+=1
            grupos[c][1]+=int(seq[i]==n)
        return grupos
    observado=medir(h)
    esperado=_referencia_aleatoria(len(h))
    return {"amostra":len(h),"rodadas_simuladas":esperado[0],"grupos":[{"confluencias":k,"total":v[0],"repeticoes":v[1],"taxa":round(100*v[1]/v[0],2) if v[0] else None,"taxa_aleatoria":esperado[1][k]} for k,v in observado.items()],"chance_teorica":round(100/37,2)}

from functools import lru_cache
@lru_cache(maxsize=101)
def _referencia_aleatoria(tamanho):
    from random import Random
    from collections import Counter
    rng=Random(2601); grupos=[[0,0] for _ in range(5)]
    for _ in range(200):
        seq=[rng.randrange(37) for _ in range(tamanho)]
        for i in range(20,tamanho):
            a=seq[:i]; r=a[-20:]; n=a[-1]; z=set(obter_vizinhos_racetrack(n,2))
            c=sum((r.count(n)>=2,sum(x%10==n%10 for x in r)>=3,sum(x in z for x in r)>=5,any(x==n and y==n for x,y in zip(a,a[1:]))))
            grupos[c][0]+=1; grupos[c][1]+=int(seq[i]==n)
    return (200*max(0,tamanho-20),[round(100*b/a,2) if a else None for a,b in grupos])

@app.get("/auditoria-confluencias")
async def auditoria():
    return auditoria_confluencias(historico_rodadas.copy())

def avaliar_oportunidade(h):
    """Alerta DESCRITIVO, nao uma previsao de roleta.
    Usa somente resultados anteriores ao proximo giro, com controle de cobertura.
    """
    if len(h) < 60:
        return None
    atual = h[0]
    cron = list(reversed(h[:100]))
    recente = h[:30]
    frequencias = Counter(recente)
    candidatos = []
    for nome, matriz in ESTRATEGIAS.items():
        bases = matriz.get(atual, [])
        if not bases:
            continue
        # A cobertura deve ser considerada: cobrir mais numeros aumenta acertos por acaso.
        for raio in (1, 2, 3):
            cobertura = set(x for base in bases for x in obter_vizinhos_racetrack(base, raio))
            if not cobertura or len(cobertura) > 18:
                continue
            # Historico de transicoes para este mesmo gatilho, somente pares completos.
            pares = [(cron[i], cron[i+1]) for i in range(len(cron)-1)]
            casos = [b for a,b in pares if a == atual]
            if len(casos) < 3:
                continue
            acertos = sum(x in cobertura for x in casos)
            taxa = acertos / len(casos)
            referencia = len(cobertura) / 37
            freq_recente = sum(x in cobertura for x in recente) / len(recente)
            repeticao = sum(a == b for a,b in pares[-30:])
            criterios = [
                taxa >= referencia + 0.15,
                freq_recente >= referencia + 0.10,
                frequencias[atual] >= 2,
                repeticao >= 1,
            ]
            if sum(criterios) < 3:
                continue
            candidatos.append((sum(criterios), taxa-referencia, -len(cobertura), nome, bases, raio, cobertura, len(casos), acertos, referencia))
    if not candidatos:
        return None
    candidatos.sort(reverse=True)
    score, diferenca, _, nome, bases, raio, cobertura, casos, acertos, referencia = candidatos[0]
    return {
        "melhor_estratégia": nome,
        "alvos_principais": bases,
        "sugestoes": sorted(cobertura),
        "mensagem": (f"SIMULACAO EXPERIMENTAL: {', '.join(map(str,bases))} | "
                     f"{raio} vizinho(s) | {len(cobertura)}/37 numeros cobertos | "
                     f"historico do gatilho {acertos}/{casos} | "
                     f"cobertura teorica {referencia*100:.1f}%. "
                     "Somente teste virtual; nao indica vantagem nem recomenda aposta."),
        "confluencias": score,
    }

def painel():
    h = historico_rodadas.copy()
    ranking = [avaliar_estratégia(nome, matriz, h) for nome, matriz in ESTRATEGIAS.items()]
    return {"tipo":"NOVA_RODADA", "ultimo_numero":h[0] if h else None,
            "historico":h[:100], "alerta":bool(ultimo_alerta), "ranking":ranking,
            "melhor_estratégia":(ultimo_alerta or {}).get("melhor_estratégia"),
            "mensagem":(ultimo_alerta or {}).get("mensagem"),
            "sugestoes":(ultimo_alerta or {}).get("sugestoes", []),
            "alvos_principais":(ultimo_alerta or {}).get("alvos_principais", []),
            "modo":"SIMULACAO ATIVA" if ultimo_alerta else "ANALISANDO",
            "placar":placar_geral.copy(),
            "backtest_agregado":{"greens":sum(r["wins"] for r in ranking),"reds":sum(r["losses"] for r in ranking)},
            "estatisticas":estatisticas(h),"auditoria_v28": {"versao_motor":"V30","amostra":len(h)}}

def processar_numero(numero: int, emitir_alerta: bool = True) -> dict:
    global ultimo_alerta, rodadas_desde_alerta
    if ultimo_alerta:
        hit = numero in ultimo_alerta["sugestoes"]
        placar_geral["greens" if hit else "reds"] += 1
    historico_rodadas.insert(0, numero)
    del historico_rodadas[100:]
    rodadas_desde_alerta += 1
    ultimo_alerta = None
    if emitir_alerta and rodadas_desde_alerta >= 3:
        ultimo_alerta = avaliar_oportunidade(historico_rodadas)
        if ultimo_alerta:
            rodadas_desde_alerta = 0
    # Alertas prospectivos exclusivamente simulados, sem ordens ou promessa de vantagem.
    return painel()


# V28: auditoria cronologica sem selecao retrospectiva de sinais.
def intervalo_wilson(acertos, total, z=1.96):
    if not total:
        return [None, None]
    p = acertos / total
    den = 1 + z*z/total
    centro = (p + z*z/(2*total))/den
    margem = z*sqrt(p*(1-p)/total + z*z/(4*total*total))/den
    return [round(100*(centro-margem),2), round(100*(centro+margem),2)]

def auditar_estrategias(hist, minimo_treino=30):
    # O historico do servidor esta do mais novo para o mais antigo.
    cron = list(reversed(hist[:100]))
    relatorio=[]
    for nome, matriz in ESTRATEGIAS.items():
        for raio in (1,2,3):
            treino=[]; teste=[]
            for i in range(len(cron)-1):
                alvos=matriz.get(cron[i], [])
                if not alvos:
                    continue
                cobertura=set(n for a in alvos for n in obter_vizinhos_racetrack(a,raio))
                if not cobertura:
                    continue
                evento={'acerto':int(cron[i+1] in cobertura),'cobertura':len(cobertura),'custo':len(cobertura),
                        'retorno':36*int(cron[i+1] in cobertura)-len(cobertura)}
                (treino if i+1<minimo_treino else teste).append(evento)
            def resumo(eventos):
                n=len(eventos); wins=sum(e['acerto'] for e in eventos)
                custo=sum(e['custo'] for e in eventos)
                esperado=sum(e['cobertura']/37 for e in eventos)
                retorno=sum(e['retorno'] for e in eventos)
                return {'amostra':n,'wins':wins,'reds':n-wins,
                        'taxa_observada':round(100*wins/n,2) if n else None,
                        'taxa_esperada_ao_acaso':round(100*esperado/n,2) if n else None,
                        'intervalo_95_wilson':intervalo_wilson(wins,n),
                        'saldo_unidades':retorno,'unidades_apostadas':custo,
                        'roi_percentual':round(100*retorno/custo,2) if custo else None}
            relatorio.append({'estrategia':nome,'vizinhos':raio,'treino':resumo(treino),'teste_fora_da_amostra':resumo(teste)})
    return {'versao_motor':'V28','amostra_rodadas':len(cron),'corte_treino':min(minimo_treino,len(cron)),
            'metodologia':'Treino: primeiras 30 rodadas cronologicas; teste: rodadas seguintes, sem ajustar regras aos resultados de teste.',
            'aviso':'Amostras pequenas, multiplas comparacoes e selecao de estrategias podem produzir falsos positivos. Resultados historicos nao preveem proximos giros.',
            'estrategias':relatorio}

@app.get('/auditoria-v28')
async def auditoria_v28():
    return auditar_estrategias(historico_rodadas.copy())

@app.get('/saude-v28')
async def saude_v28():
    return {'motor':'V29','historico':len(historico_rodadas),'horario_utc':datetime.now(timezone.utc).isoformat()}

@app.get("/saude-v29")
async def saude_v29():
    return {"motor":"V30","historico":len(historico_rodadas),"modo":"simulacao_prospectiva"}

@app.post("/simular")
async def simular(payload: dict = Body(...)):
    # Cobertura fixa escolhida pelo usuário; não seleciona entradas futuras.
    alvos = payload.get("alvos", [])
    if not isinstance(alvos,list) or not alvos or any(type(n) is not int or not 0<=n<=36 for n in alvos):
        return {"erro":"Informe números de 0 a 36"}
    h = historico_rodadas.copy()
    linhas=[]
    for r in range(4):
        c=set(x for n in alvos for x in obter_vizinhos_racetrack(n,r))
        wins=sum(n in c for n in h)
        linhas.append({"raio":r,"cobertura":len(c),"probabilidade":round(100*len(c)/37,2),"wins":wins,"reds":len(h)-wins,"liquido":36*wins-len(c)*len(h)})
    return {"amostra":len(h),"simulacoes":linhas}

# ==========================================
# 4. DASHBOARD FRONTEND HTML (Injetado via App)
# ==========================================
# (Aguardando o seu index.html customizado para substituição)

# ==========================================
# 5. ROTAS DE API
# ==========================================
@app.get("/", response_class=HTMLResponse)
async def home():
    try:
        with open("templates/index.html", "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return "<h1>Arquivo index.html não encontrado na pasta templates/</h1>"

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    await websocket.send_json(painel())
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.post("/injetar-numero/{numero}")
async def injetar_numero(numero: int, x_event_id: str | None = Header(default=None)):
    if not 0 <= numero <= 36:
        raise HTTPException(400, "Numero invalido")
    if x_event_id and len(x_event_id) > 128:
        raise HTTPException(400, "Identificador invalido")
    if x_event_id and x_event_id in recebidos:
        if recebidos[x_event_id] != numero:
            raise HTTPException(409, "Identificador ja utilizado")
        return {"status": "sucesso", "duplicado": True, "dados": painel()}
    dados_analise = processar_numero(numero)
    if x_event_id:
        recebidos[x_event_id] = numero
        if len(recebidos) > MAX_IDS:
            recebidos.popitem(last=False)
    await manager.broadcast(dados_analise)
    return {"status": "sucesso", "dados": dados_analise}

@app.post("/injetar-lote")
async def injetar_lote(payload: dict = Body(...), x_event_id: str | None = Header(default=None)):
    """
    Injeta múltiplos números de uma só vez (ex: "15, 32, 0, 12, 5" ou "15 32 0 12")
    """
    raw_text = payload.get("numeros", "")
    try:
        cleaned_text = raw_text.replace(',', ' ').replace(';', ' ').replace('\n', ' ')
        numeros = [int(n) for n in cleaned_text.split() if n.strip().isdigit()]
        validos = [n for n in numeros if 0 <= n <= 36]
        
        if not validos:
            raise HTTPException(400, "Nenhum numero valido")
        if x_event_id and len(x_event_id)>128:
            raise HTTPException(400, "Identificador invalido")
        fingerprint = tuple(validos[-100:])
        if x_event_id and x_event_id in lotes_recebidos:
            if lotes_recebidos[x_event_id] != fingerprint:
                raise HTTPException(409, "Identificador ja utilizado")
            return {"status":"sucesso", "duplicado":True, "dados":painel()}
        # Limpa histórico antigo e reinicia placar para a nova análise dos 100 números
        global historico_rodadas, placar_geral, ultimos_alvos_cobertura, ultimo_alerta, rodadas_desde_alerta
        historico_rodadas = []
        placar_geral = {"greens": 0, "reds": 0}
        ultimos_alvos_cobertura = set()
        ultimo_alerta = None
        rodadas_desde_alerta = 999
        
        # Processa do mais antigo para o mais recente
        historico_rodadas = list(reversed(validos[-100:]))
        if x_event_id:
            lotes_recebidos[x_event_id] = fingerprint
            if len(lotes_recebidos)>MAX_IDS:
                lotes_recebidos.popitem(last=False)
        dados_finais = painel() if historico_rodadas else None
            
        if dados_finais:
            await manager.broadcast(dados_finais)
            return {"status": "sucesso", "total_processado": len(validos), "dados": dados_finais}
            
        return {"status": "erro", "mensagem": "Nenhum número válido encontrado na sequência."}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Historico invalido")
