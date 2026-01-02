"""
Telegram bot implementation with LLM-based natural language understanding.
Handles user messages, uses LLM to parse intent, and delegates to business logic.
"""

import re
import logging
import time
import asyncio
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes
from logic.actions import ADD_TRANSACTION, GET_LAST_TRANSACTIONS, GET_SOURCE_BALANCE, GET_TOTAL_BALANCE, GET_ACTIVE_SOURCES, EDIT_TRANSACTION, DELETE_TRANSACTION
from logic.handlers import handle_add_transaction, handle_get_last_transactions, handle_get_source_balance, handle_get_total_balance, handle_get_active_sources, prepare_transaction
from llm.client import parse_user_message, generate_acknowledgment
from sheets.storage import get_all_sources, source_exists, create_source

# Configure logging
logger = logging.getLogger(__name__)


# In-memory session storage for partial transaction data during clarifications
# Format: {user_id: {"partial_data": {...}, "waiting_for": "field_name" | "source_confirmation"}}
user_sessions = {}


async def safe_reply(update: Update, text: str):
    """
    Safely reply to a Telegram message, ensuring text is never empty.
    
    If text is empty or only whitespace, uses a default fallback message.
    
    Args:
        update: Telegram update object
        text: Message text to send
    
    Raises:
        Exception: If Telegram API call fails
    """
    if not text or not text.strip():
        text = "❌ Something went wrong while confirming your transaction. Please try again."
    
    await update.message.reply_text(text)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle incoming text messages from Telegram users using LLM-based parsing.
    
    Flow:
    1. User sends natural language message
    2. DETERMINISTIC: Check for peer-to-peer transfer patterns (sent/paid X to Y)
    3. LLM parses intent for other transaction types
    4. If clarification needed, store partial data and ask user
    5. If complete, add transaction to Google Sheets
    6. Generate natural language acknowledgment using LLM
    
    Args:
        update: The incoming update from Telegram
        context: Context object for the bot
    """
    user_id = update.message.from_user.id
    message_text = update.message.text.strip()
    
    try:
        # Start timing the request
        request_start = time.time()
        
        # DEBUG: Log incoming message
        logger.debug(f"📨 Message from user {user_id}: {message_text}")
        
        # CHECK FOR CANCEL COMMANDS (before everything)
        cancel_keywords = r'\b(cancel|stop|abort|nevermind)\b'
        if re.search(cancel_keywords, message_text, re.IGNORECASE):
            if user_id in user_sessions:
                del user_sessions[user_id]
                logger.debug(f"🚫 User {user_id} cancelled transaction")
                await safe_reply(update, "❌ Transaction cancelled.\nWhat would you like to do next?")
                return
        
        # Check if user has a partial session (waiting for clarification)
        if user_id in user_sessions:
            # User is responding to a clarification request
            await handle_clarification_response(update, context, message_text, user_id)
            logger.info(f"⏱ Total request time: {time.time() - request_start:.2f}s")
            return
        
        # DETERMINISTIC SOURCE OVERRIDE: Check for "add this to <source>" patterns
        # This allows users to explicitly override the inferred source
        source_override_pattern = r'\b(?:add|put|credit|transfer)\s+(?:this|amount|money)\s+(?:to|into|in)\s+(\w+(?:\s+\w+)*)'
        source_override_match = re.search(source_override_pattern, message_text, re.IGNORECASE)
        
        if source_override_match:
            override_source = source_override_match.group(1).strip().lower()
            logger.debug(f"🔍 Source override pattern detected: '{override_source}'")
            
            # Check if source exists
            if source_exists(override_source):
                logger.debug(f"✅ Source '{override_source}' exists - will use as override")
                # Store the override source in context for later use
                # We'll pass this to the LLM parsing through the message context
                # For now, we'll handle it after LLM parsing
            else:
                logger.debug(f"⚠️ Source '{override_source}' does not exist - will ask to create")
        
        # DETERMINISTIC INBOUND P2P PARSING: Check for "X sent me Y", "received Y from X", "got Y from X"
        # This handles inbound money with automatic INCOME detection
        inbound_p2p_pattern = r'(?:(\w+(?:\s+\w+)*)\s+)?(?:sent|paid|transferred)\s+(?:me\s+)?(\d+(?:\.\d+)?)|(?:received|got)\s+(\d+(?:\.\d+)?)\s+(?:from|by)\s+(\w+(?:\s+\w+)*)'
        inbound_match = re.search(inbound_p2p_pattern, message_text, re.IGNORECASE)
        if inbound_match:
            groups = inbound_match.groups()
            amount_str = groups[1] or groups[2]  # Get amount from either pattern
            sender = groups[0] or groups[3]  # Get sender from either pattern
            
            if amount_str and sender:
                # Sanitize sender: remove trailing intent phrases (to, for, etc.)
                # Example: "srikanth to apply ipo" -> "srikanth"
                sender = re.split(r'\b(?:to|for)\b', sender, flags=re.IGNORECASE)[0].strip().lower()
                logger.debug(f"🔍 Inbound P2P pattern: received {amount_str} from {sender}")
                
                # Auto-generate INCOME transaction intent
                parsed_intent = {
                    "action": ADD_TRANSACTION,
                    "amount": float(amount_str),
                    "type": "INCOME",
                    "category": "gift",
                    "source": sender,
                    "description": f"Received money from {sender}",
                    "clarification_needed": None
                }
                
                # Proceed directly to transaction handling
                await handle_add_transaction_intent(update, context, parsed_intent, user_id, message_text)
                logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s (inbound P2P, no LLM)")
                return
        
        # DETERMINISTIC P2P PARSING: Check for "sent/paid/gave <amount> to <name>" patterns
        # This avoids LLM failures on peer-to-peer transfers
        # Updated regex supports multi-word names like "srikanth reddy", "john_doe", "ram-kumar"
        p2p_pattern = r'\b(sent|paid|gave)\s+(\d+(?:\.\d+)?)\s+to\s+([a-zA-Z][a-zA-Z\s_-]+)'
        p2p_match = re.search(p2p_pattern, message_text, re.IGNORECASE)
        if p2p_match:
            amount_str = p2p_match.group(2)
            counterparty = p2p_match.group(3).strip().lower()  # Strip whitespace and lowercase
            
            logger.debug(f"🔍 P2P pattern: sent {amount_str} to {counterparty}")
            
            # Check if counterparty exists as a source
            if source_exists(counterparty):
                logger.debug(f"✅ Source '{counterparty}' exists - bypassing LLM")
                
                # Construct parsed_intent manually (no LLM call)
                parsed_intent = {
                    "action": ADD_TRANSACTION,
                    "amount": float(amount_str),
                    "type": "EXPENSE",
                    "category": None,
                    "source": counterparty,
                    "description": f"Sent money to {counterparty}",
                    "clarification_needed": None
                }
                
                # Proceed directly to transaction handling
                await handle_add_transaction_intent(update, context, parsed_intent, user_id, message_text)
                logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s (no LLM)")
                return
            else:
                logger.warning(f"⚠️ Source '{counterparty}' not found - falling back to LLM")
        
        # Parse the user message using LLM (for non-P2P messages or unknown counterparties)
        logger.debug("🧠 Calling LLM for intent parsing...")
        llm_start = time.time()
        parsed_intent = parse_user_message(message_text)
        logger.debug(f"⏱ LLM parsing took {time.time() - llm_start:.2f}s")
        
        # APPLY SOURCE OVERRIDE if detected (after LLM parsing)
        # Override detected earlier and now we apply it if this is an ADD_TRANSACTION
        if parsed_intent.get("action") == ADD_TRANSACTION and source_override_match:
            override_source = source_override_match.group(1).strip().lower()
            
            if source_exists(override_source):
                logger.debug(f"✅ Applying source override: {override_source}")
                parsed_intent["source"] = override_source
                parsed_intent["clarification_needed"] = None  # Clear any clarification
            else:
                # Source doesn't exist - ask user to confirm creation
                logger.debug(f"⚠️ Source '{override_source}' doesn't exist - asking to create")
                user_sessions[user_id] = {
                    "partial_data": parsed_intent,
                    "pending_source": override_source,
                    "waiting_for": "source_confirmation"
                }
                await safe_reply(update, f"Source '{override_source}' does not exist. Do you want to create it? (yes/no)")
                return
        
        # Handle unknown or error actions
        if parsed_intent.get("action") == "UNKNOWN":
            error_msg = parsed_intent.get("clarification_needed", "I didn't understand that. Could you rephrase?")
            await safe_reply(update, error_msg)
            return
        
        # Handle EDIT_TRANSACTION action
        if parsed_intent.get("action") == EDIT_TRANSACTION:
            transaction_id = parsed_intent.get("transaction_id")
            new_amount = parsed_intent.get("new_amount")
            
            # Check if we need clarification
            if parsed_intent.get("clarification_needed"):
                user_sessions[user_id] = {
                    "partial_data": parsed_intent,
                    "waiting_for": "clarification"
                }
                await safe_reply(update, parsed_intent["clarification_needed"])
                return
            
            # All required fields present
            if not transaction_id or not new_amount:
                await safe_reply(update, "I need the transaction ID and new amount to edit a transaction.")
                return
            
            # Proceed with edit
            try:
                from logic.handlers import handle_edit_transaction
                edit_result = handle_edit_transaction(transaction_id, new_amount)
                
                # Generate acknowledgment for the edit
                acknowledgment = (
                    f"✅ Transaction {transaction_id} updated successfully.\n"
                    f"💰 Old amount: ₹{edit_result['old_amount']:.2f}\n"
                    f"💰 New amount: ₹{edit_result['new_amount']:.2f}\n"
                    f"💼 {edit_result['source'].capitalize()} balance: ₹{edit_result['source_balance']:.2f}\n"
                    f"💰 Total balance: ₹{edit_result['total_balance']:.2f}"
                )
                await safe_reply(update, acknowledgment)
                logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s (edit transaction)")
                return
            
            except ValueError as e:
                logger.error(f"❌ Edit validation error: {str(e)}")
                await safe_reply(update, f"❌ Cannot edit transaction: {str(e)}")
            except Exception as e:
                logger.error(f"❌ Edit failed: {str(e)}", exc_info=True)
                await safe_reply(update, "❌ Failed to edit transaction. Please try again.")
            return
        
        # Handle DELETE_TRANSACTION action
        if parsed_intent.get("action") == DELETE_TRANSACTION:
            transaction_id = parsed_intent.get("transaction_id")
            
            # Check if we need clarification
            if parsed_intent.get("clarification_needed"):
                user_sessions[user_id] = {
                    "partial_data": parsed_intent,
                    "waiting_for": "clarification"
                }
                await safe_reply(update, parsed_intent["clarification_needed"])
                return
            
            # All required fields present
            if not transaction_id:
                await safe_reply(update, "I need the transaction ID to delete a transaction.")
                return
            
            # Proceed with deletion
            try:
                from logic.handlers import handle_delete_transaction
                delete_result = handle_delete_transaction(transaction_id)
                
                # Generate acknowledgment for the deletion
                type_emoji = "📈" if delete_result['type'] == "INCOME" else "📉"
                acknowledgment = (
                    f"🗑️ Transaction {transaction_id} deleted successfully.\n"
                    f"{type_emoji} Type: {delete_result['type']} | Amount: ₹{delete_result['amount']:.2f}\n"
                    f"💼 {delete_result['source'].capitalize()} balance: ₹{delete_result['source_balance']:.2f}\n"
                    f"💰 Total balance: ₹{delete_result['total_balance']:.2f}"
                )
                await safe_reply(update, acknowledgment)
                logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s (delete transaction)")
                return
            
            except ValueError as e:
                logger.error(f"❌ Delete validation error: {str(e)}")
                await safe_reply(update, f"❌ Cannot delete transaction: {str(e)}")
            except Exception as e:
                logger.error(f"❌ Delete failed: {str(e)}", exc_info=True)
                await safe_reply(update, "❌ Failed to delete transaction. Please try again.")
            return
        
        # Handle GET_LAST_TRANSACTIONS action
        if parsed_intent.get("action") == GET_LAST_TRANSACTIONS:
            # Extract filter parameters from LLM response
            limit = parsed_intent.get("limit", 5)
            source = parsed_intent.get("source")
            month = parsed_intent.get("month")
            
            # Call handler with filters
            result_message = handle_get_last_transactions(n=limit, source=source, month=month)
            await update.message.reply_text(result_message)
            logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s")
            return
        
        # Handle GET_SOURCE_BALANCE action
        if parsed_intent.get("action") == GET_SOURCE_BALANCE:
            source = parsed_intent.get("source")
            if not source:
                await safe_reply(update, "Which source balance do you want to check?")
                return
            result_message = handle_get_source_balance(source)
            await safe_reply(update, result_message)
            return
        
        # Handle GET_TOTAL_BALANCE action
        if parsed_intent.get("action") == GET_TOTAL_BALANCE:
            result_message = handle_get_total_balance()
            await update.message.reply_text(result_message)
            logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s")
            return
        
        # Handle GET_ACTIVE_SOURCES action
        if parsed_intent.get("action") == GET_ACTIVE_SOURCES:
            result_message = handle_get_active_sources()
            await safe_reply(update, result_message)
            logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s")
            return
        
        # Handle ADD_TRANSACTION action
        if parsed_intent.get("action") == ADD_TRANSACTION:
            await handle_add_transaction_intent(update, context, parsed_intent, user_id, message_text)
            logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s")
            return
        
        # Fallback for unexpected action types
        await safe_reply(update, "I'm not sure how to handle that request.")
        logger.debug(f"⏱ Total request time: {time.time() - request_start:.2f}s")
    
    except Exception as e:
        logger.error(f"❌ Error processing message: {e}", exc_info=True)
        await safe_reply(update, f"❌ An error occurred: {str(e)}")


async def handle_add_transaction_intent(update: Update, context: ContextTypes.DEFAULT_TYPE, 
                                        parsed_intent: dict, user_id: int, message_text: str = None):
    """
    Handle ADD_TRANSACTION intent from LLM parsing.
    
    Checks if all required fields are present:
    - If yes: Add transaction and acknowledge
    - If no: Ask for clarification and store partial data
    
    Special handling for source selection:
    - If ONLY source is missing, use "source_selection" state
    - This ensures source is validated in Python, never sent to LLM
    
    Special handling for peer-to-peer transfers:
    - Detects "to <name>" patterns in EXPENSE transactions
    - Auto-assigns source if name exists in Source_Balances
    
    Args:
        update: Telegram update object
        context: Telegram context
        parsed_intent: Parsed JSON from LLM
        user_id: User's Telegram ID
        message_text: Original user message (optional, for counterparty detection)
    """
    # NORMALIZATION: Detect peer-to-peer transfers ("sent/paid X to Y")
    # If EXPENSE with no source, extract counterparty from "to <name>" pattern
    trans_type = parsed_intent.get("type")
    source = parsed_intent.get("source")
    amount = parsed_intent.get("amount")
    
    if trans_type == "EXPENSE" and not source and amount and message_text:
        # Extract potential counterparty name after "to" (supports multi-word names)
        match = re.search(r'to\s+([a-zA-Z][a-zA-Z\s_-]+)', message_text, re.IGNORECASE)
        if match:
            potential_source = match.group(1).strip().lower()
            # Check if this name exists as a source
            if source_exists(potential_source):
                logger.debug(f"✅ Auto-detected counterparty source: {potential_source}")
                parsed_intent["source"] = potential_source
                source = potential_source  # Update local variable
    
    # Check if LLM identified need for clarification
    if parsed_intent.get("clarification_needed"):
        # Store partial transaction data in session
        user_sessions[user_id] = {
            "partial_data": parsed_intent,
            "waiting_for": "clarification"
        }
        
        # Send clarification question to user
        await safe_reply(update, parsed_intent["clarification_needed"])
        return
    
    # Extract fields from parsed intent
    amount = parsed_intent.get("amount")
    trans_type = parsed_intent.get("type")
    category = parsed_intent.get("category")
    source = parsed_intent.get("source")
    description = parsed_intent.get("description")
    
    # Validate required fields (amount, type, source)
    if not amount or not trans_type or not source:
        # Check if ONLY source is missing (amount and type are present)
        # In this case, use "source_selection" state to avoid LLM parsing
        if amount and trans_type and not source:
            # Only source is missing - handle as source selection
            available_sources = get_all_sources()
            if available_sources:
                source_list = ", ".join(available_sources)
                clarification_msg = f"From which source should I deduct ₹{amount}?\nAvailable sources: {source_list}"
            else:
                clarification_msg = f"From which source should I deduct ₹{amount}?\nYou can create a new source."
            
            # CRITICAL: Remove clarification_needed to prevent stale LLM state
            parsed_intent.pop("clarification_needed", None)
            
            # Store with "source_selection" state - NOT "clarification"
            user_sessions[user_id] = {
                "partial_data": parsed_intent,
                "waiting_for": "source_selection"
            }
            
            await safe_reply(update, clarification_msg)
            return
        
        # Multiple fields missing - use regular clarification flow
        missing_fields = []
        
        if not amount:
            missing_fields.append("amount")
        if not trans_type:
            missing_fields.append("type (income or expense)")
        if not source:
            missing_fields.append("source")
        
        clarification_msg = f"I need more information. Please provide: {', '.join(missing_fields)}"
        
        # Store partial data with "clarification" state
        user_sessions[user_id] = {
            "partial_data": parsed_intent,
            "waiting_for": "clarification"
        }
        
        await safe_reply(update, clarification_msg)
        return
    
    # All required fields present - add the transaction
    # CRITICAL ATOMIC ORDER (MUST NOT CHANGE):
    # 1. Prepare transaction (validation only, no writes)
    # 2. Commit transaction (ONLY place where sheets are mutated)
    # 3. Generate acknowledgment POST-COMMIT (has real balances)
    # 4. Send Telegram message with fallback
    # If ANY step fails before commit, transaction is NOT written
    try:
        # STEP 1: Prepare transaction (validation only, no sheet writes)
        logger.debug(f"📝 Preparing transaction: amount={amount}, source={source}, type={trans_type}")
        transaction_row, delta, timestamp = prepare_transaction(
            amount=amount,
            source=source,
            trans_type=trans_type,
            category=category,
            description=description
        )
        logger.debug(f"✅ Transaction prepared: ID={transaction_row[0]}")
        
        # STEP 2: Commit transaction to Google Sheets (ONLY HERE sheets are mutated)
        # Run blocking Google Sheets I/O in thread pool to prevent event loop blocking
        logger.info("💾 Committing transaction to Google Sheets...")
        from logic.handlers import commit_transaction
        loop = asyncio.get_running_loop()
        transaction_result = await loop.run_in_executor(None, commit_transaction, transaction_row, source, delta, timestamp)
        logger.warning(f"✅ Transaction committed: ID={transaction_result['id']}, balance={transaction_result['balance']}")
        
        # STEP 3: Generate acknowledgment POST-COMMIT (now has real balances)
        logger.debug("🧠 Generating acknowledgment...")
        acknowledgment = generate_acknowledgment(transaction_result)
        
        # STEP 4: HARD FALLBACK for LLM failures (MANDATORY)
        # If LLM returns empty or None, we have a real fallback message
        if not acknowledgment or not acknowledgment.strip():
            logger.warning("⚠️ LLM returned empty acknowledgment, using fallback")
            acknowledgment = (
                f"✅ Transaction added successfully.\n"
                f"💼 {source.capitalize()} balance: ₹{transaction_result['balance']:.2f}\n"
                f"💰 Total balance: ₹{transaction_result['total_balance']:.2f}"
            )
        
        logger.debug(f"✅ Acknowledgment ready ({len(acknowledgment)} chars)")
        
        # STEP 5: Send Telegram message
        logger.debug("📤 Sending Telegram reply...")
        await safe_reply(update, acknowledgment)
        logger.debug("✅ Telegram reply sent")
    
    except ValueError as e:
        logger.error(f"❌ Validation error: {str(e)}")
        await safe_reply(update, f"❌ Error: {str(e)}")
    except Exception as e:
        logger.error(f"❌ Transaction failed: {str(e)}", exc_info=True)
        await safe_reply(update, "❌ Failed to add transaction. Please try again.")


async def handle_clarification_response(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                        message_text: str, user_id: int):
    """
    Handle user's response to a clarification request.
    
    Three distinct paths:
    1. source_selection: User selecting a source (DETERMINISTIC, Python-validated)
    2. source_confirmation: User confirming source creation (yes/no)
    3. clarification: User providing missing info (amount, type, etc. - goes to LLM)
    
    Args:
        update: Telegram update object
        context: Telegram context
        message_text: User's clarification response
        user_id: User's Telegram ID
    """
    # Get stored partial data
    session = user_sessions.get(user_id)
    if not session:
        # No session found, treat as new message
        if user_id in user_sessions:
            del user_sessions[user_id]
        await handle_message(update, context)
        return
    
    partial_data = session.get("partial_data", {})
    waiting_for = session.get("waiting_for", "clarification")
    
    # PATH 1: User is selecting a source (DETERMINISTIC, no LLM)
    if waiting_for == "source_selection":
        user_source = message_text.strip().lower()
        
        # Check if source exists
        if source_exists(user_source):
            # Source exists - use it and proceed with transaction
            partial_data["source"] = user_source
            del user_sessions[user_id]
            await handle_add_transaction_intent(update, context, partial_data, user_id)
            return
        else:
            # Source doesn't exist - ask if user wants to create it
            user_sessions[user_id] = {
                "partial_data": partial_data,
                "pending_source": user_source,
                "waiting_for": "source_confirmation"
            }
            await safe_reply(update, f"Source '{user_source}' does not exist. Do you want to create it? (yes/no)")
            return
    
    # PATH 2: User is confirming/selecting a source for creation
    if waiting_for == "source_confirmation":
        user_response = message_text.strip().lower()
        pending_source = session.get("pending_source", "").lower()
        
        # Check if user is confirming the new source creation
        if user_response in ["yes", "y"]:
            # Create the source
            try:
                create_source(pending_source, initial_balance=0.0)
                # Update partial data with the new source
                partial_data["source"] = pending_source
                # Clear session and proceed with transaction
                del user_sessions[user_id]
                await handle_add_transaction_intent(update, context, partial_data, user_id)
            except Exception as e:
                logger.error(f"Error creating source: {e}")
                await safe_reply(update, f"❌ Failed to create source: {str(e)}")
                if user_id in user_sessions:
                    del user_sessions[user_id]
            return
        
        elif user_response in ["no", "n"]:
            # User doesn't want to create the source
            await safe_reply(update, "Okay, please choose an existing source or provide a different one.")
            available_sources = get_all_sources()
            if available_sources:
                source_list = ", ".join(available_sources)
                await safe_reply(update, f"Available sources: {source_list}")
            if user_id in user_sessions:
                del user_sessions[user_id]
            return
        else:
            # User provided a different source - go back to source_selection
            if source_exists(user_response):
                # New source exists - use it
                partial_data["source"] = user_response
                del user_sessions[user_id]
                await handle_add_transaction_intent(update, context, partial_data, user_id)
                return
            else:
                # New source doesn't exist - ask confirmation again
                user_sessions[user_id] = {
                    "partial_data": partial_data,
                    "pending_source": user_response,
                    "waiting_for": "source_confirmation"
                }
                await safe_reply(update, f"Source '{user_response}' does not exist. Do you want to create it? (yes/no)")
                return
    
    # CRITICAL GUARD: Prevent PATH 3 execution for source selection/confirmation
    # LLM must NEVER be invoked when waiting_for is source_selection or source_confirmation
    if waiting_for in ["source_selection", "source_confirmation"]:
        # This should never happen if PATH 1/2 are correct, but guard anyway
        logger.warning(f"⚠️ Reached PATH 3 guard with waiting_for={waiting_for}. Resetting session.")
        if user_id in user_sessions:
            del user_sessions[user_id]
        await safe_reply(update, "Let's start over. What would you like to do?")
        return
    
    # PATH 3: Regular clarification - user is providing missing information (amount, type, etc.)
    # This is the ONLY path where LLM is used for parsing
    # Create a context message for the LLM that includes previous partial data
    context_message = f"User previously said they want to add a transaction. "
    context_message += f"Partial data: amount={partial_data.get('amount')}, "
    context_message += f"type={partial_data.get('type')}, "
    context_message += f"source={partial_data.get('source')}, "
    context_message += f"category={partial_data.get('category')}. "
    context_message += f"Now user says: {message_text}"
    
    # Parse the clarification response with context
    parsed_intent = parse_user_message(context_message)
    
    # Merge with partial data (new data overrides old)
    merged_intent = {**partial_data, **parsed_intent}
    
    # Clear the session
    del user_sessions[user_id]
    
    # Process the merged intent
    if merged_intent.get("action") == ADD_TRANSACTION:
        await handle_add_transaction_intent(update, context, merged_intent, user_id)
    else:
        await safe_reply(update, "Let's start over. What would you like to do?")


def create_telegram_bot(token):
    """
    Create and return the Telegram bot application.
    
    Args:
        token (str): Telegram Bot API token from environment variable
    
    Returns:
        Application: The configured telegram bot application
    """
    # Create the Application instance with the bot token
    application = Application.builder().token(token).build()
    
    # Add message handler for all text messages (excluding commands)
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )
    
    return application
