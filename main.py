"""Entry point — starts the Telegram bot and APScheduler reminders together."""
import logging
import os

from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main():
    from agent.reminders import register_jobs, set_send_fn
    from bridge.telegram_adapter import build_app, send_message_to_phone

    # Wire reminder notifications to Telegram
    set_send_fn(send_message_to_phone)

    # Start background scheduler for reminders
    scheduler = BackgroundScheduler(timezone="America/Bogota")
    register_jobs(scheduler)
    scheduler.start()
    logger.info("Scheduler started.")

    # Start Telegram bot (blocking)
    app = build_app()
    logger.info("Rental Manager bot started. Waiting for messages...")
    app.run_polling()

    scheduler.shutdown()


if __name__ == "__main__":
    main()
