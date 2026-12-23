# Price Tracker

Vigila el precio de productos de tiendas online, guarda su histórico y avisa por Telegram cuando bajan. Pensado para una Raspberry Pi con Docker.

Tiendas con lector propio: Amazon, MediaMarkt, PcComponentes, El Corte Inglés, eBay y AliExpress. En el resto se prueba con los datos estructurados de la página.

## Arrancar

```bash
cp .env.example .env   # rellena al menos SECRET_KEY y el primer administrador
docker compose up -d --build
```

La web queda en `http://<ip>:8766`. Desde **Admin** se crean códigos de invitación para más usuarios. Para vincular Telegram, envía al bot el código con el que se registró la cuenta.

## Cómo se lee un precio

1. Petición simple a la tienda.
2. Si la tienda la rechaza o no aparece el precio, segundo intento con Chromium.
3. Si tampoco funciona, se guarda el motivo. Se ve en la web y, tras 3 fallos seguidos, llega un aviso por Telegram.

Los productos se comprueban cada `CHECK_INTERVAL_HOURS` horas, un minuto después de arrancar y al pulsar **Comprobar ahora** en la web o el bot.

## Copias de seguridad

Cada día se guarda una copia en `/data/backups` y se conservan las últimas `BACKUP_KEEP` (7). Están en el mismo disco que la base de datos, así que no protegen si falla la tarjeta SD: descarga una de vez en cuando desde **Admin → Descargar copia de seguridad**. Contiene los datos de todos los usuarios; guárdala en un sitio privado.

Para restaurar una copia:

```bash
docker compose stop
docker compose run --rm --no-deps price-tracker sh -c \
  'rm -f /data/db.sqlite3-wal /data/db.sqlite3-shm && cp /data/backups/price-tracker-AAAA-MM-DD.sqlite3 /data/db.sqlite3'
docker compose up -d
```

## Desarrollo

Requiere Python 3.11.

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest
DATABASE_URL=sqlite+aiosqlite:///./data/dev.sqlite3 uvicorn app.main:app --reload --port 8766
```

Para añadir una tienda, crea un módulo en `app/scrapers/` con `parse(soup, url)` y `scrape(url)` y regístralo en `scraper_for`.
