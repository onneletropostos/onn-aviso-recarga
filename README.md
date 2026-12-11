# ONN Eletropostos – aviso de recarga

Envia um e-mail para a ONN sempre que uma recarga **começa** em um eletroposto da ONN.

## Como funciona
- O **cron-job.org** dispara este workflow a cada 5 minutos (o agendamento do próprio GitHub fica de reserva, mas atrasa muito).
- O `aviso.py` consulta a API OCPI da Tupi, encontra sessões novas com status `ACTIVE` e manda um e-mail por recarga, com os dados do motorista, a posição da recarga no dia e o faturamento do dia até aquele momento.
- As sessões já avisadas ficam guardadas no cache do Actions (`state.json`), para não repetir e-mail.

## Segredos necessários (Settings → Secrets and variables → Actions)
- `TUPI_TOKEN` – token da API da Tupi (admin Tupi → API).
- `GMAIL_APP_PASSWORD` – senha de app da conta de e-mail da ONN.
- `IGNORAR_EMAILS` – opcional; e-mails de motoristas que não geram aviso, separados por vírgula.

## Manutenção
- Novo ponto: acrescente o stationID em `PONTOS` e `PONTOS_ASSUNTO` no `aviso.py`.
- Teste: Actions → Aviso de recarga ONN → Run workflow → modo `teste` (manda um e-mail de exemplo).

O repositório é público: o script nunca imprime dados de clientes no log.
