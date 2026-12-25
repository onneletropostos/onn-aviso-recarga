"""ONN Eletropostos – aviso por e-mail quando um carro inicia uma recarga (roda no GitHub Actions).

Atenção: o repositório é público, então este script NÃO imprime dados de clientes no log.
"""
import html
import json
import os
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

BASE_URL = "https://ocpi.tupinrg.app"
JANELA_MIN = 60          # busca sessões atualizadas nos últimos X minutos
MAX_IDS = 300
DIAS_PAINEL = 7          # dias de histórico no painel do widget
STATE_FILE = "state.json"
PONTOS = {
    "1128738895": "Ponto 01 – Vila Nova (Due FitClub)",
    # "STATION_ID": "Ponto 02 – Ponta Aguda (Mr Pet)",
}
# Nome curto do ponto usado só no assunto do e-mail
PONTOS_ASSUNTO = {
    "1128738895": "Due FitClub",
    # "STATION_ID": "Mr Pet",
}

# E-mails de motoristas que NÃO geram aviso (ex.: recargas do próprio dono).
# Vem do segredo IGNORAR_EMAILS no GitHub, separados por vírgula.
IGNORAR_EMAILS = {e.strip().lower() for e in os.environ.get("IGNORAR_EMAILS", "").split(",") if e.strip()}

GMAIL_USER = os.environ.get("GMAIL_USER", "onn.suporte@gmail.com")
EMAIL_DESTINO = os.environ.get("EMAIL_DESTINO") or GMAIL_USER


def tupi_get(url, tentativas=3):
    req = urllib.request.Request(url, headers={
        "Authorization": "Token " + os.environ["TUPI_TOKEN"].strip(),
        "Accept": "application/json",
        "User-Agent": "ONN-Eletropostos/1.0",
    })
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == tentativas - 1:  # erro 4xx não adianta repetir
                raise
        except Exception:
            if i == tentativas - 1:
                raise
        time.sleep(5)


def minutos_desde(iso):
    if not iso:
        return 999
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - dt).total_seconds() / 60


def carregar_estado():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def salvar_estado(ids):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(ids[-MAX_IDS:], f)


def enviar_email(s, dados, numero_dia=None, faturado_dia=None):
    titulo = "Recarga iniciada"
    u = dados.get("user_data") or {}
    cupom = dados.get("coupon")
    ponto = PONTOS.get(str(s.get("location_id")), f"Estação {s.get('location_id')}")

    inicio = "—"
    if s.get("start_date_time"):
        dt = datetime.fromisoformat(s["start_date_time"].replace("Z", "+00:00"))
        inicio = dt.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M")

    carros = ", ".join(
        " ".join(x for x in [c.get("brand"), c.get("model")] if x)
        + (f" ({c['capacity']} kWh)" if c.get("capacity") else "")
        for c in (u.get("cars") or [])
    ) or "não cadastrado"
    cupom_txt = f"{cupom.get('name')} ({cupom.get('code')})" if cupom else "—"

    rua = ", ".join(x for x in [u.get("street_name"), u.get("number")] if x)
    cidade = "/".join(x for x in [u.get("city"), u.get("state")] if x)
    endereco = " – ".join(x for x in [rua, u.get("district"), cidade] if x)
    if u.get("zip_code"):
        endereco = (endereco + f" – CEP {u['zip_code']}") if endereco else f"CEP {u['zip_code']}"

    faturamento = (
        "R$ " + f"{faturado_dia:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        if faturado_dia is not None else None
    )
    # Só os valores, sem rótulos; linhas sem informação não aparecem
    linhas = [
        u.get("name") or "Motorista não informado",
        u.get("email"),
        f"{numero_dia}ª recarga do dia" if numero_dia else None,
        f"Faturamento do dia: {faturamento}" if faturamento else None,
        carros if u.get("cars") else None,
        inicio if inicio != "—" else None,
        u.get("phone"),
        endereco,
        f"Cupom: {cupom_txt}" if cupom else None,
        ponto,
    ]
    linhas = [str(x) for x in linhas if x]
    # Barra vertical no fim de cada linha (menos a última) para separar as informações
    linhas = [v + " |" if i < len(linhas) - 1 else v for i, v in enumerate(linhas)]
    corpo = (
        '<div style="font-family:Arial;font-size:14px;line-height:1.7">'
        + "<br>".join(
            (f"<b>{html.escape(v[:-2])}</b> |" if v.endswith(" |") else f"<b>{html.escape(v)}</b>")
            if i == 0 else html.escape(v)
            for i, v in enumerate(linhas)
        )
        + "</div>"
    )

    msg = EmailMessage()
    ponto_assunto = PONTOS_ASSUNTO.get(str(s.get("location_id")), ponto)
    msg["Subject"] = f"⚡ Recarga Iniciada – {ponto_assunto}"
    msg["From"] = f"ONN Eletropostos <{GMAIL_USER}>"
    msg["To"] = EMAIL_DESTINO
    msg.set_content("\n".join(linhas))
    msg.add_alternative(corpo, subtype="html")

    enviar_msg(msg)


def enviar_msg(msg):
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as smtp:
        smtp.login(GMAIL_USER, os.environ["GMAIL_APP_PASSWORD"].replace(" ", ""))
        smtp.send_message(msg)


def buscar_sessoes(date_from):
    """Sessões atualizadas desde date_from, com paginação (até 5 páginas de 200)."""
    todas = []
    for pagina in range(5):
        url = (f"{BASE_URL}/2.2.1/sessions?limit=200&offset={pagina * 200}"
               f"&date_from={urllib.parse.quote(date_from)}")
        lote = tupi_get(url).get("data") or []
        todas += lote
        if len(lote) < 200:
            break
    return todas


def gerar_painel(sessoes, tz):
    """Escreve painel.json para o widget do celular. SÓ NÚMEROS: nada de nome, e-mail ou telefone,
    porque o arquivo fica público."""
    hoje = datetime.now(tz).date()

    def inicio_local(s):
        return datetime.fromisoformat(s["start_date_time"].replace("Z", "+00:00")).astimezone(tz)

    validas = sorted(
        (s for s in sessoes
         if s.get("start_date_time")
         and (s.get("status") == "ACTIVE" or (s.get("status") == "COMPLETED" and (s.get("kwh") or 0) > 0))),
        key=inicio_local,
    )

    def valor(s):
        return round((s.get("total_cost") or {}).get("incl_vat") or 0, 2)

    def kwh(s):
        return round(s.get("kwh") or 0, 2)

    def iso(s):
        return inicio_local(s).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    de_hoje = [s for s in validas if inicio_local(s).date() == hoje]
    ativas = [s for s in validas if s.get("status") == "ACTIVE"]
    dias = []
    for i in range(DIAS_PAINEL - 1, -1, -1):
        d = hoje - timedelta(days=i)
        do_dia = [s for s in validas if inicio_local(s).date() == d]
        dias.append({
            "data": d.isoformat(),
            "recargas": len(do_dia),
            "kwh": round(sum(kwh(s) for s in do_dia), 2),
            "faturamento": round(sum(valor(s) for s in do_dia), 2),
        })

    painel = {
        "atualizado": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ponto": next(iter(PONTOS_ASSUNTO.values()), "ONN"),
        "agora": {
            "carregando": len(ativas),
            "desde": iso(ativas[-1]) if ativas else None,
            "kwh": round(sum(kwh(s) for s in ativas), 2),
            "valor": round(sum(valor(s) for s in ativas), 2),
        },
        "hoje": {
            "recargas": len(de_hoje),
            "kwh": round(sum(kwh(s) for s in de_hoje), 2),
            "faturamento": round(sum(valor(s) for s in de_hoje), 2),
            "lista": [
                {"inicio": iso(s), "kwh": kwh(s), "valor": valor(s), "ativa": s.get("status") == "ACTIVE"}
                for s in de_hoje
            ],
        },
        "dias": dias,
    }
    with open("painel.json", "w", encoding="utf-8") as f:
        json.dump(painel, f, ensure_ascii=False)
    print("Painel gerado.")


def main():
    avisadas = carregar_estado()
    salvar_estado(avisadas)  # garante que o arquivo exista para o cache


    if os.environ.get("MODO") == "teste":
        enviar_email(
            {"id": "TESTE", "status": "ACTIVE", "location_id": "1128738895",
             "start_date_time": datetime.now(timezone.utc).isoformat()},
            {"user_data": {"name": "Motorista Teste", "email": "teste@exemplo.com",
                           "phone": "+5547999999999",
                           "cars": [{"brand": "BYD", "model": "Dolphin Mini", "capacity": 38}]}},
            3, 125.40,  # exemplo de nº da recarga e faturamento do dia
        )
        print("E-mail de teste enviado.")

    # Busca desde o início do dia (para numerar as recargas do dia) ou a janela, o que for mais antigo
    tz = ZoneInfo("America/Sao_Paulo")
    hoje = datetime.now(tz).date()
    # 7 dias para trás: o painel do widget mostra a semana
    inicio_semana = datetime.combine(hoje - timedelta(days=DIAS_PAINEL - 1), datetime.min.time(), tz).astimezone(timezone.utc)
    janela = datetime.now(timezone.utc) - timedelta(minutes=JANELA_MIN)
    date_from = min(inicio_semana, janela).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        sessoes = buscar_sessoes(date_from)
    except urllib.error.HTTPError as e:
        # Falha temporária da Tupi: não derruba a execução, a próxima tenta de novo
        print(f"Aviso: Tupi respondeu HTTP {e.code} na consulta de sessões. Tenta de novo na próxima.")
        return
    except Exception as e:
        print(f"Aviso: Tupi não respondeu ({type(e).__name__}). Tenta de novo na próxima.")
        return
    print(f"Conexão com a Tupi OK – {len(sessoes)} sessão(ões) na janela.")
    gerar_painel(sessoes, tz)

    # Numeração das recargas de hoje (em andamento ou concluídas com energia), por ordem de início
    def inicio_local(s):
        return datetime.fromisoformat(s["start_date_time"].replace("Z", "+00:00")).astimezone(tz)
    do_dia = sorted(
        (s for s in sessoes
         if s.get("start_date_time") and inicio_local(s).date() == hoje
         and (s.get("status") == "ACTIVE" or (s.get("status") == "COMPLETED" and (s.get("kwh") or 0) > 0))),
        key=inicio_local,
    )
    numero = {str(s.get("id")): i + 1 for i, s in enumerate(do_dia)}
    # Soma bruta das recargas de hoje (as em andamento entram com o valor parcial)
    faturado = sum((s.get("total_cost") or {}).get("incl_vat") or 0 for s in do_dia)

    # Só recargas em andamento (ACTIVE) que ainda não foram avisadas
    novas = [s for s in sessoes if s.get("status") == "ACTIVE" and str(s.get("id")) not in avisadas]
    enviados = 0
    for s in novas:
        sid = str(s.get("id"))
        dados = {}
        try:
            path = "/".join(urllib.parse.quote(str(x)) for x in
                            [s.get("country_code") or "BR", s.get("party_id"), s.get("id")])
            dados = tupi_get(f"{BASE_URL}/extra/v1/sessions/{path}/user-data").get("data") or {}
        except Exception as e:
            print(f"Aviso: não consegui buscar o motorista ({type(e).__name__}).")

        u = dados.get("user_data") or {}
        if (u.get("email") or "").strip().lower() in IGNORAR_EMAILS:
            print("Recarga de e-mail ignorado – sem aviso.")
        else:
            try:
                enviar_email(s, dados, numero.get(sid), faturado)
                enviados += 1
            except Exception as e:
                print(f"Aviso: falha ao enviar e-mail ({type(e).__name__}). Tenta de novo na próxima.")
                continue

        avisadas.append(sid)
        salvar_estado(avisadas)

    print(f"{enviados} aviso(s) enviado(s).")


if __name__ == "__main__":
    main()