# Bot de Alertas de Precio para Telegram

[![Tests](https://github.com/leandrososa/stock-alerts/actions/workflows/tests.yml/badge.svg)](https://github.com/leandrososa/stock-alerts/actions/workflows/tests.yml)

[English](README.md) | **Español**

Un bot de Telegram gratuito y autoalojado (*self-hosted*) que te notifica cuando acciones de EE. UU., acciones argentinas (BYMA), criptomonedas o cotizaciones del dólar en Argentina cruzan el precio que elijas.

## Características

- Hasta 100 alertas activas por usuario por defecto (`MAX_ALERTS_PER_USER`), sobre cualquier cantidad de activos
- Cuatro mercados: acciones de EE. UU., Argentina (BYMA), criptomonedas y cotizaciones del dólar argentino (MEP, CCL, blue...)
- Alertas de subida (`above`) y bajada (`below`), varias a la vez en un mismo comando
- Alertas recurrentes que notifican cada vez que el precio vuelve a cruzar el objetivo
- Notificaciones push por Telegram, con botones para rearmar la alerta, crear el siguiente nivel o consultar el precio
- Precios de BYMA mostrados también en dólares según la cotización del dólar MEP
- Gestión de alertas desde Telegram o desde la línea de comandos
- Fuentes de datos gratuitas: Yahoo Finance, CoinGecko y DolarApi
- Un solo proceso con base de datos SQLite, sin servicios adicionales

## Activos soportados

| Mercado | Ejemplos de símbolos | Fuente |
|---------|----------------------|--------|
| 🇺🇸 Acciones EE. UU. | `AAPL`, `TSLA`, `NVDA` | Yahoo Finance |
| 🇦🇷 Argentina (BYMA) | `GGAL.BA`, `YPFD.BA`, `PAMP.BA` | Yahoo Finance |
| 🪙 Criptomonedas | `$BTC`, `$ETH`, `$SOL` | CoinGecko |
| 💵 Dólar argentino | `USD.MEP`, `USD.CCL`, `USD.BLUE`, `USD.OFICIAL`, `USD.MAYORISTA`, `USD.CRIPTO`, `USD.TARJETA` | [DolarApi](https://dolarapi.com) |

Usa el prefijo `$` para criptomonedas. Sin él, cualquier ticker de hasta cinco letras se interpreta siempre como una acción de EE. UU., incluso si coincide con una cripto: `LTC` es LTC Properties y `BTC` es el ETF Grayscale Bitcoin Mini Trust. Los nombres completos de criptomonedas como `BITCOIN` funcionan sin prefijo. Las criptomonedas más comunes se reconocen por su ticker (`$BTC`, `$HBAR`, ...). Para cualquier otra, usa su ID de CoinGecko, es decir, la última parte de su URL en CoinGecko (por ejemplo `$render-token`).

Las cotizaciones del dólar requieren el prefijo `USD.` (`DOLAR.MEP` también funciona), ya que nombres como `CCL` coinciden con tickers de EE. UU. Las alertas sobre el dólar usan el precio de venta, en ARS.

## Inicio rápido

### Requisitos

- Python 3.10 o superior, o Docker
- Una cuenta de Telegram

### 1. Crear un bot de Telegram

1. Abre Telegram e inicia un chat con [@BotFather](https://t.me/BotFather).
2. Envía `/newbot` y sigue las instrucciones.
3. Copia el **token del bot** (tiene un formato similar a `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`).

### 2. Ejecutar en local

```bash
git clone https://github.com/leandrososa/stock-alerts.git
cd stock-alerts

python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # luego configura TELEGRAM_BOT_TOKEN en .env
python -m bot.main
```

Abre tu bot en Telegram y envía `/start`.

### 3. Ejecutar con Docker

```bash
docker build -t price-alert-bot .
docker run -d \
  --name alert-bot \
  --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/storage:/app/storage" \
  price-alert-bot
```

La base de datos se guarda en `./storage`, de modo que las alertas sobreviven a reinicios y reconstrucciones del contenedor. Para hacer una copia de seguridad, detén primero el bot y copia todos los archivos `alerts.db*`: SQLite mantiene los cambios recientes en `alerts.db-wal` hasta incorporarlos en `alerts.db`.

El bot corre con un usuario sin privilegios (UID 10001). Al arrancar, el contenedor le asigna la propiedad de `/app/storage`, incluidos archivos creados por imágenes anteriores que corrían como `root`, por lo que en el host `./storage` queda con propietario UID 10001.

## Comandos del bot

| Comando | Descripción | Ejemplo |
|---------|-------------|---------|
| `/start` | Mensaje de bienvenida | `/start` |
| `/help` | Mostrar todos los comandos | `/help` |
| `/add` | Crear una o más alertas | `/add AAPL above 150` |
| `/list` (`/alerts`) | Mostrar tus alertas activas | `/list` |
| `/listgroup` | Mostrar tus alertas agrupadas por activo | `/listgroup` |
| `/remove` (`/delete`) | Eliminar una alerta por ID | `/remove 5` |
| `/clear` | Eliminar todas tus alertas | `/clear` |
| `/price` (`/p`) | Consultar el precio actual | `/price TSLA` |
| `/dolar` (`/usd`) | Cotizaciones del dólar argentino | `/dolar` |
| `/stats` | Estadísticas del bot | `/stats` |

La interfaz del bot está en inglés, al igual que las palabras clave `above`, `below` y `repeat`. Los precios aceptan punto o coma decimal (`33.5` o `33,5`), sin punto como separador de miles (escribe `1600,50`, no `1.600,50`; una coma seguida de exactamente tres dígitos como `1,600` se interpreta como miles).

### Ejemplos

```text
/add AAPL above 180                  # Acción de EE. UU.
/add GGAL.BA below 500               # Acción argentina (precio en ARS)
/add $BTC above 50000                # Bitcoin
/add $ETH below 3000                 # Ethereum
/add AAPL 140 160                    # Rango: por debajo de 140 y por encima de 160
/add $BTC above 52000 below 48000    # Rango con direcciones explícitas
/add GGAL below 33.5 30 above 45     # Tres alertas: cada dirección aplica a los precios siguientes
/add $BTC above 100000 repeat        # Notificar cada vez que Bitcoin cruce los $100k
/add USD.MEP above 1600              # Dólar MEP por encima de 1600 ARS
/price $HBAR                         # Criptomoneda menos común
/price NVDA                          # Precio de NVIDIA
/price GGAL.BA                       # Precio en ARS y su equivalente en USD al tipo de cambio MEP
```

### Alertas recurrentes y botones

Una alerta normal se dispara una vez y luego se desactiva. Agrega `repeat` para mantenerla activa: tras dispararse, espera a que el precio retroceda un `REARM_MARGIN_PERCENT` (1 % por defecto) respecto del objetivo y vuelve a dispararse la próxima vez que cruce el umbral. Este margen evita una avalancha de mensajes cuando el precio oscila cerca del objetivo. Usa `/remove` para detener una alerta recurrente.

Cada notificación de alerta incluye botones:

- **🔁 Re-arm**: reactiva una alerta ya disparada. Al igual que una alerta recurrente, espera primero a que el precio retroceda.
- **📈 New at +5%** / **📉 New at -5%**: crea la siguiente alerta un 5 % más allá del objetivo, o del precio actual si ya avanzó más.
- **🗑 Delete**: detiene una alerta recurrente.
- **💰 Price**: muestra el precio actual.

En `/list`, 🔁 identifica las alertas recurrentes y *"waiting to re-arm"* indica alertas que ya se dispararon y están esperando a que el precio retroceda.

## Línea de comandos

También puedes gestionar alertas desde la terminal. La CLI escribe en la misma base de datos que el bot, por lo que el bot en ejecución detecta las nuevas alertas y envía las notificaciones a Telegram.

Configura `TELEGRAM_CHAT_ID` con tu ID de usuario de Telegram (puedes obtenerlo con [@userinfobot](https://t.me/userinfobot)), o pásalo con `--chat-id`:

```bash
python -m bot.cli add AAPL above 180
python -m bot.cli add '$BTC' 48000 52000    # encierra entre comillas los símbolos con $ en la shell
python -m bot.cli add GGAL below 33.5 30 above 45 repeat
python -m bot.cli list
python -m bot.cli remove 5
python -m bot.cli --chat-id 123456789 list
```

Con Docker, ejecuta los mismos comandos dentro del contenedor:

```bash
docker exec alert-bot python -m bot.cli --chat-id 123456789 add GGAL.BA below 500
```

## Configuración

Los ajustes se leen desde variables de entorno o desde un archivo `.env` (ver [.env.example](.env.example)).

| Variable | Obligatoria | Valor por defecto | Descripción |
|----------|-------------|-------------------|-------------|
| `TELEGRAM_BOT_TOKEN` | Sí | – | Token del bot obtenido con BotFather |
| `TELEGRAM_CHAT_ID` | No | – | Chat ID por defecto para la CLI |
| `ALLOWED_USER_IDS` | No | – | IDs de usuario de Telegram autorizados a usar el bot, separados por comas. Si se deja vacía, cualquiera que encuentre el bot podrá usarlo. Los usuarios no autorizados reciben un mensaje con su propio ID |
| `MAX_ALERTS_PER_USER` | No | `100` | Máximo de alertas activas por usuario. `0` para sin límite |
| `CHECK_INTERVAL_SECONDS` | No | `120` | Cada cuántos segundos se consultan los precios |
| `DATABASE_PATH` | No | `alerts.db` | Ruta de la base de datos SQLite (`/app/storage/alerts.db` en Docker) |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING` o `ERROR` |
| `REARM_MARGIN_PERCENT` | No | `1` | Cuánto (en %) debe retroceder el precio más allá del objetivo antes de que una alerta disparada pueda volver a activarse |
| `COINGECKO_API_KEY` | No | – | Clave de API de CoinGecko para límites de peticiones más altos |
| `COINGECKO_API_BASE_URL` | No | – | URL base de la API de CoinGecko. Usa `https://api.coingecko.com/api/v3` para claves Demo |
| `COINGECKO_API_KEY_TYPE` | No | `auto` | `demo`, `pro` o `auto` |

El bot funciona sin clave de CoinGecko. Una [clave Demo](https://www.coingecko.com/en/api) gratuita ofrece límites de uso más estables.

## Despliegue

El bot utiliza *long polling*, por lo que necesita una máquina encendida las 24 horas pero no requiere puertos públicos ni dominio. La mejor opción gratuita es el plan [Oracle Cloud Always Free](https://www.oracle.com/cloud/free/): desde mediados de 2026 incluye hasta 2 núcleos ARM y 12 GB de RAM (antes eran 4 núcleos y 24 GB), más que suficiente para este bot. Nunca entra en suspensión y mantiene la base de datos SQLite en disco persistente. Oracle puede reclamar instancias Always Free que permanezcan casi inactivas durante una semana; pasar la cuenta a *Pay As You Go* elimina ese riesgo y no se cobra nada mientras te mantengas dentro de los límites gratuitos. Si prefieres evitar el registro y los problemas de capacidad de Oracle, un VPS económico de pago (como Hetzner, alrededor de 4 €/mes) ejecuta exactamente la misma configuración con Docker. Las plataformas gratuitas que suspenden las aplicaciones, como el plan gratuito de Render, perderán alertas.

Consulta [DEPLOY_ORACLE.md](DEPLOY_ORACLE.md) (en inglés) para una guía paso a paso.

## Cómo funciona

```text
┌──────────────┐        ┌────────────────────┐        ┌──────────────────────┐
│   Telegram   │ ◀────▶ │     Bot Python     │ ◀────▶ │   APIs de precios    │
│ (tu celular) │        │ - Comandos         │        │ - Yahoo (EE.UU., AR) │
└──────────────┘        │ - Motor de alertas │        │ - CoinGecko (cripto) │
                        │ - Base SQLite      │        │ - DolarApi (dólar)   │
                        └────────────────────┘        └──────────────────────┘
```

Cada `CHECK_INTERVAL_SECONDS`, el bot consulta los precios de todos los activos con alertas activas. Cuando una alerta se cumple, te envía un mensaje por Telegram y la marca como finalizada o, si es repetitiva, espera a que el precio retroceda antes de volver a dispararse.

Las alertas y su estado (disparada, esperando rearme, mensaje aún no enviado) se guardan en la base de datos SQLite, así que nada se pierde al reiniciar el bot. Si un mensaje no puede enviarse —por ejemplo, porque el bot estaba detenido o Telegram no respondía en ese momento—, se reintenta en comprobaciones posteriores, marcado como retrasado, durante un máximo de 24 horas. Al arrancar, el bot comprueba los precios de inmediato. El log de inicio muestra la ruta de la base de datos y cuántas alertas activas cargó.

## Actualización de los datos

| Mercado | Retraso habitual |
|---------|------------------|
| Acciones EE. UU. | ~15 minutos |
| Argentina | ~15 minutos |
| Criptomonedas | ~1–5 minutos |
| Cotizaciones del dólar | Unos minutos en horario de mercado |

Los datos bursátiles en tiempo real requieren suscripciones de pago. Para alertas personales de precio, los datos gratuitos suelen ser suficientes.

## Limitaciones

- Los datos de Yahoo Finance no son oficiales y pueden tener retrasos o interrupciones breves.
- La API gratuita de CoinGecko tiene límites de peticiones (alrededor de 30 llamadas por minuto con una clave Demo).
- Las alertas solo se comprueban mientras el bot está en ejecución.

## Desarrollo

```bash
pip install -r requirements-dev.txt

# Ejecutar los tests (no requiere acceso a red ni token de Telegram)
pytest

# Ejecutar el bot con logs de depuración
LOG_LEVEL=DEBUG python -m bot.main
```

Los tests se ejecutan automáticamente en GitHub Actions en cada `push` y `pull request`.

Estructura del proyecto:

```text
bot/       Handlers de Telegram, motor de alertas, base de datos y CLI
data/      Obtención de precios y detección de símbolos
tests/     Suite de tests (pytest)
config.py  Configuración cargada desde variables de entorno
```

## Licencia

[MIT](LICENSE)
