"""
Main entry point for the Finance Agent Telegram bot.
Orchestrates bot initialization and startup.
"""

import os
import logging
from dotenv import load_dotenv
from telegram import Update
from bot.telegram_bot import create_telegram_bot
from sheets.storage import initialize_total_balance_if_missing


def main():
    """
    Initialize and run the Telegram bot with all configured handlers.
    """
    # Configure logging - INFO level for startup (to see initialization)
    # WARNING level in production to reduce noise
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    logger = logging.getLogger(__name__)
    
    # Load environment variables from .env file
    load_dotenv()
    
    # Get Telegram Bot Token from environment variable
    telegram_bot_token = os.getenv('TELEGRAM_BOT_TOKEN')
    
    if not telegram_bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN environment variable is not set")
    
    logger.info("=" * 50)
    logger.info("💰 Finance Agent Bot - Starting...")
    logger.info("=" * 50)
    
    # Initialize Account_Summary sheet (must be called once at startup)
    logger.info("Initializing database...")
    try:
        initialize_total_balance_if_missing()
        logger.info("✅ Database initialized successfully")
    except Exception as e:
        logger.error(f"❌ Failed to initialize database: {e}")
        logger.warning("⚠️  Continuing bot startup despite database init failure")
    
    # Create the Telegram bot application
    application = create_telegram_bot(telegram_bot_token)
    
    # Start the bot using polling
    # allowed_updates: Accept all types of updates from Telegram
    # drop_pending_updates: Ignore pending messages from before bot started
    logger.info("✅ Bot initialized and listening for messages...")
    logger.info("Press Ctrl+C to stop.\n")
    
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logging.info("\n\n⛔ Bot stopped by user")
    except Exception as e:
        logging.error(f"\n\n❌ Fatal error: {e}", exc_info=True)
        raise
