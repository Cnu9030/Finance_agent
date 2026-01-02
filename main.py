"""
Main entry point for the Finance Agent Telegram bot.

IMPORTANT: This bot has been migrated to WEBHOOK-based architecture.

PRODUCTION DEPLOYMENT (Vercel/Serverless):
- Use api/telegram_webhook.py as the entry point
- Configure Vercel to run: uvicorn api.telegram_webhook:app --host 0.0.0.0 --port $PORT
- Telegram webhook must be registered at: https://api.telegram.org/bot<TOKEN>/setWebhook?url=<YOUR_DOMAIN>/webhook

LOCAL DEVELOPMENT (Polling for testing):
- This file still provides a polling mode for local testing
- Run this file directly to test the bot locally with polling
- For production, always use the webhook endpoint

Migration Details:
- All business logic (handlers, storage, LLM) remains UNCHANGED
- Only the entry point and message routing mechanism changed
- handle_message() is reused as-is in both polling and webhook modes
- Database initialization moved to webhook startup event
"""

import os
import logging
from dotenv import load_dotenv
from telegram import Update
from bot.telegram_bot import create_telegram_bot
from sheets.storage import initialize_total_balance_if_missing


def main():
    """
    Initialize and run the Telegram bot with polling (LOCAL DEVELOPMENT ONLY).
    
    For production deployment on Vercel/serverless, use api/telegram_webhook.py instead.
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
    logger.info("💰 Finance Agent Bot - Starting (POLLING MODE)...")
    logger.info("=" * 50)
    logger.info("ℹ️  For production, use webhook mode via api/telegram_webhook.py")
    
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
    
    # Start the bot using polling (LOCAL DEVELOPMENT ONLY)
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
