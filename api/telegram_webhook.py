"""
Telegram Webhook Handler for Vercel Serverless Deployment

This module provides a FastAPI-based webhook endpoint for receiving Telegram updates.
Designed for serverless platforms (Vercel, AWS Lambda, etc.) that cannot run long-polling.

Architecture:
- Receives incoming Telegram updates via HTTP POST to /webhook
- Parses JSON payload into telegram.Update objects
- Routes updates through existing handle_message handler
- Returns HTTP 200 for Vercel compatibility (stateless execution)

Security:
- Validates X-Telegram-Bot-API-Secret-Token header (if configured)
- Validates message source is from Telegram
"""

import os
import json
import logging
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException, Header
from telegram import Update, Bot
from telegram.ext import Application, MessageHandler, filters
from bot.telegram_bot import handle_message
from sheets.storage import initialize_total_balance_if_missing

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

# Get configuration from environment
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
WEBHOOK_SECRET = os.getenv('TELEGRAM_WEBHOOK_SECRET')  # Optional: for added security

if not TELEGRAM_BOT_TOKEN:
    raise ValueError("TELEGRAM_BOT_TOKEN environment variable is not set")

# Global Application instance (created once, reused for all requests)
_telegram_app: Optional[Application] = None


def get_telegram_app() -> Application:
    """
    Get or create the global Telegram Application instance.
    
    This function ensures we initialize the Application only once,
    reducing cold start overhead on serverless platforms.
    
    The Application holds:
    - Bot token and API client
    - Registered message handlers (handle_message)
    - User session storage (for clarifications)
    
    Returns:
        Application: The initialized Telegram bot application
    """
    global _telegram_app
    
    if _telegram_app is None:
        logger.info("🤖 Initializing Telegram Application...")
        
        # Create Application with bot token
        _telegram_app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
        
        # Register the existing message handler
        # This reuses the production handle_message logic from bot/telegram_bot.py
        _telegram_app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
        )
        
        logger.info("✅ Telegram Application initialized")
    
    return _telegram_app


# Create FastAPI application
app = FastAPI(
    title="Finance Agent Telegram Webhook",
    description="Webhook handler for Telegram Bot API updates",
    version="1.0.0"
)


@app.on_event("startup")
async def startup():
    """
    FastAPI startup event handler.
    Initializes database on cold start (first deployment).
    """
    logger.info("=" * 50)
    logger.info("💰 Finance Agent Bot - Webhook Startup")
    logger.info("=" * 50)
    
    # Initialize Account_Summary sheet (must be called once)
    logger.info("Initializing database...")
    try:
        initialize_total_balance_if_missing()
        logger.info("✅ Database initialized successfully")
    except Exception as e:
        logger.error(f"❌ Failed to initialize database: {e}")
        logger.warning("⚠️  Continuing webhook startup despite database init failure")
    
    # Initialize Telegram application
    get_telegram_app()


@app.post("/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: Optional[str] = Header(None)):
    """
    Webhook endpoint for receiving Telegram updates.
    
    Expected POST payload: Telegram Update JSON object
    Reference: https://core.telegram.org/bots/api#update
    
    Args:
        request: FastAPI Request object
        x_telegram_bot_api_secret_token: Secret token from Telegram (optional, for verification)
    
    Returns:
        dict: {"ok": true} for Vercel/serverless compatibility
    
    Error Handling:
        All errors return HTTP 200 with {"ok": true} to prevent Telegram retries
        while logging the actual error for debugging
    """
    try:
        # Verify secret token if configured
        if WEBHOOK_SECRET and x_telegram_bot_api_secret_token != WEBHOOK_SECRET:
            logger.warning("❌ Invalid webhook secret token received")
            return {"ok": True}  # Return 200 to avoid retries
        
        # Parse incoming JSON payload
        try:
            body = await request.json()
        except json.JSONDecodeError as e:
            logger.error(f"❌ Invalid JSON payload: {e}")
            return {"ok": True}  # Return 200 to avoid retries
        
        logger.debug(f"📨 Webhook received update: {body.get('update_id', 'unknown')}")
        
        # Convert JSON to telegram.Update object
        # Update.de_json() is the standard way to deserialize Telegram updates
        try:
            update = Update.de_json(body, get_telegram_app().bot)
        except Exception as e:
            logger.error(f"❌ Failed to parse Telegram update: {e}")
            return {"ok": True}  # Return 200 to avoid retries
        
        # Skip updates that don't contain messages (e.g., callback queries, edits)
        if not update.message:
            logger.debug(f"⏭️  Skipping non-message update: {update.update_id}")
            return {"ok": True}
        
        # Process the update through the Telegram application
        # This routes the message to registered handlers (MessageHandler -> handle_message)
        try:
            await get_telegram_app().process_update(update)
        except Exception as e:
            logger.error(f"❌ Error processing update {update.update_id}: {e}", exc_info=True)
            # Return 200 even on processing error to prevent Telegram from retrying
            return {"ok": True}
        
        logger.debug(f"✅ Update {update.update_id} processed successfully")
        return {"ok": True}
    
    except Exception as e:
        logger.error(f"❌ Unexpected webhook error: {e}", exc_info=True)
        # Always return 200 for Vercel compatibility (serverless function must complete)
        return {"ok": True}


@app.get("/health")
async def health_check():
    """
    Health check endpoint for monitoring.
    Used by Vercel and other platforms to verify the webhook is running.
    
    Returns:
        dict: {"status": "ok"} if healthy
    """
    return {"status": "ok", "service": "Finance Agent Telegram Webhook"}


@app.get("/")
async def root():
    """
    Root endpoint. Provides basic info about the webhook.
    """
    return {
        "service": "Finance Agent Telegram Webhook",
        "version": "1.0.0",
        "endpoints": {
            "webhook": "POST /webhook",
            "health": "GET /health"
        }
    }
