"""ONN Eletropostos – aviso por e-mail quando um carro inicia uma recarga (roda no GitHub Actions).

Atenção: o repositório é público, então este script NÃO imprime dados de clientes no log.
"""
import html
import json
import os
import smtplib
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

BASE_URL = "https://ocpi.tupinrg.app"
JANELA_MIN = 60          # busca sessões atualizadas nos últimos X minutos
MAX_IDS = 300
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

GMAIL_USER = os.environ.get("GMAIL_USER", "onn.suporte@gmail.com")
EMAIL_DESTINO = os.environ.get("EMAIL_DESTINO") or GMAIL_USER


def tupi_get(url):
    req = urllib.request.Request(url, headers={
        "Authorization": "Token " + os.environ["TUPI_TOKEN"].strip(),
        "Accept": "application/json",
        "User-Agent": "ONN-Eletropostos/1.0",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def carregar_estado():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def salvar_estado(ids):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(ids[-MAX_IDS:], f)


def enviar_email(s, dados):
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

    linhas = [
        ("Ponto", ponto),
        ("Início", inicio),
        ("Motorista", u.get("name") or "não informado"),
        ("E-mail", u.get("email") or "—"),
        ("Telefone", u.get("phone") or "—"),
        ("Endereço", endereco or "—"),
        ("Carro(s)", carros),
        ("Cupom", cupom_txt),
        ("Sessão", s.get("id")),
    ]
    corpo = (
        '<table style="font-family:Arial;font-size:14px;border-collapse:collapse">'
        + "".join(
            f'<tr><td style="padding:4px 12px 4px 0;color:#666">{k}</td>'
            f'<td style="padding:4px 0"><b>{html.escape(str(v))}</b></td></tr>'
            for k, v in linhas
        )
        + "</table>"
    )

    msg = EmailMessage()
    ponto_assunto = PONTOS_ASSUNTO.get(str(s.get("location_id")), ponto)
    msg["Subject"] = f"⚡ {titulo} – {u.get('name') or 'motorista'} – {ponto_assunto}"
    msg["From"] = f"ONN Eletropostos <{GMAIL_USER}>"
    msg["To"] = EMAIL_DESTINO
    msg.set_content("\n".join(f"{k}: {v}" for k, v in linhas))
    msg.add_alternative(corpo, subtype="html")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as smtp:
        smtp.login(GMAIL_USER, os.environ["GMAIL_APP_PASSWORD"].replace(" ", ""))
        smtp.send_message(msg)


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
        )
        print("E-mail de teste enviado.")

    date_from = (datetime.now(timezone.utc) - timedelta(minutes=JANELA_MIN)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"{BASE_URL}/2.2.1/sessions?limit=100&date_from={urllib.parse.quote(date_from)}"
    try:
        sessoes = tupi_get(url).get("data") or []
    except urllib.error.HTTPError as e:
        print(f"ERRO: Tupi respondeu HTTP {e.code} na consulta de sessões.")
        sys.exit(1)
    print(f"Conexão com a Tupi OK – {len(sessoes)} sessão(ões) na janela.")

    # Só recargas em andamento (ACTIVE) que ainda não foram avisadas
    novas = [s for s in sessoes if s.get("status") == "ACTIVE" and str(s.get("id")) not in avisadas]
    for s in novas:
        dados = {}
        try:
            path = "/".join(urllib.parse.quote(str(x)) for x in
                            [s.get("country_code") or "BR", s.get("party_id"), s.get("id")])
            dados = tupi_get(f"{BASE_URL}/extra/v1/sessions/{path}/user-data").get("data") or {}
        except Exception as e:  # sem dados do motorista, avisa só com a sessão
            print(f"Aviso: não consegui buscar o motorista ({type(e).__name__}).")
        enviar_email(s, dados)
        avisadas.append(str(s.get("id")))
        salvar_estado(avisadas)

    print(f"{len(novas)} aviso(s) enviado(s).")


if __name__ == "__main__":
    main()
