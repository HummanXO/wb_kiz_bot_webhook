import asyncio
import logging
import signal
import traceback

from aiohttp import web, ClientTimeout
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

from . import config
from .storage.session_store import InMemorySessionStore
from .bot.handlers import register_handlers


async def _on_startup(bot: Bot):
    if not config.WEBHOOK_URL:
        raise RuntimeError("WEBHOOK_URL is required in webhook mode")
    await bot.set_webhook(
        url=config.WEBHOOK_URL,
        secret_token=config.WEBHOOK_SECRET or None,
        drop_pending_updates=config.WEBHOOK_DROP_PENDING,
    )


async def _on_shutdown(bot: Bot):
    try:
        await bot.delete_webhook()
    except Exception:
        pass


async def main():
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if not config.BOT_TOKEN:
        print("ENV BOT_TOKEN не задан")
        return

    try:
        w, h = map(int, config.LABEL_SIZE.lower().split("x"))
        if w <= 0 or h <= 0:
            raise ValueError
    except Exception:
        print(f"Неверный LABEL_SIZE: {config.LABEL_SIZE}. Ожидаю '58x40' или '40x30'.")
        return

    session = AiohttpSession(timeout=ClientTimeout(total=120, connect=30, sock_connect=30, sock_read=120))
    bot = Bot(token=config.BOT_TOKEN, session=session)
    dp = Dispatcher()

    store = InMemorySessionStore()
    register_handlers(dp, store)
    dp.startup.register(_on_startup)
    dp.shutdown.register(_on_shutdown)

    print(
        f"Bot started. API_BASE={config.API_BASE} LABEL_SIZE={config.LABEL_SIZE} WORKDIR={config.WORKDIR.resolve()}"
    )
    print(
        "CONTENT_TOKEN=" + ("SET" if config.CONTENT_TOKEN else "NOT SET (photos/colors/vendors limited)")
    )
    print(
        f"PHOTO_DEBUG={'ON' if config.PHOTO_DEBUG else 'OFF'} (set PHOTO_DEBUG=1 in .env to enable)"
    )
    print(
        f"ORDERS_LOOKBACK_DAYS={config.ORDERS_LOOKBACK_DAYS}"
    )

    app = web.Application()
    SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=config.WEBHOOK_SECRET or None,
    ).register(app, path=config.WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, config.WEB_SERVER_HOST, config.WEB_SERVER_PORT)
    await site.start()

    print(
        f"Webhook listening on http://{config.WEB_SERVER_HOST}:{config.WEB_SERVER_PORT}{config.WEBHOOK_PATH}"
    )
    if config.WEBHOOK_URL:
        print(f"Telegram webhook URL set to {config.WEBHOOK_URL}")

    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # Windows may not support signal handling in asyncio
            pass

    await stop_event.wait()

    await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
