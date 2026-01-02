"""
Business logic handlers.
Pure business logic without any Telegram/UI dependencies.
These functions implement the core transaction logic.
"""

from datetime import datetime
from sheets.storage import (
    add_transaction_row, 
    get_last_n_rows, 
    get_source_balance as storage_get_source_balance, 
    update_source_balance,
    get_total_balance_cached,
    get_next_transaction_id,
    get_filtered_transactions
)


def format_transactions_as_cards(rows):
    """
    Format transaction rows as card-style blocks for Telegram.
    
    Args:
        rows (list): List of transaction rows
                    Format: [Id, Date, Time, Type, Amount, Category, Source, Description]
    
    Returns:
        str: Formatted card-style blocks for Telegram chat
    """
    if not rows:
        return "No transactions found."
    
    cards = []
    for row in rows:
        try:
            # Extract fields
            id_col = row[0] if len(row) > 0 else ""
            date = row[1] if len(row) > 1 else ""
            time = row[2] if len(row) > 2 else ""
            trans_type = row[3] if len(row) > 3 else ""
            amount = row[4] if len(row) > 4 else ""
            category = row[5] if len(row) > 5 else ""
            source = row[6] if len(row) > 6 else ""
            description = row[7] if len(row) > 7 else ""
            
            # Build card block
            card = f"🔹 {date} · {time} | ID: {id_col}\n"
            
            # Show transaction type with emoji
            type_emoji = "📈" if trans_type == "INCOME" else "📉"
            card += f"{type_emoji} Type: {trans_type}\n"
            card += f"Amount: ₹{amount}\n"
            card += f"Source: {source}\n"
            
            # Add optional fields only if present
            if category and category.strip():
                card += f"Category: {category}\n"
            if description and description.strip():
                card += f"Desc: {description}\n"
            
            cards.append(card.rstrip())  # Remove trailing newline from last field
        except Exception as e:
            continue
    
    # Join all cards with blank lines
    return "\n\n".join(cards)


def prepare_transaction(amount, source, trans_type=None, category=None, description=None):
    """
    PHASE 1: Prepare and validate transaction WITHOUT writing to Google Sheets.
    
    Performs all validations and builds transaction data for later commit.
    Does NOT call add_transaction_row() or update_source_balance().
    
    Args:
        amount (float or str): The transaction amount
        source (str): The source of the transaction (e.g., "salary", "savings", "cash")
        trans_type (str, optional): Transaction type - "INCOME" or "EXPENSE"
        category (str, optional): Category (e.g., "groceries", "salary")
        description (str, optional): Additional description
    
    Returns:
        tuple: (transaction_row, delta, timestamp) ready for commit
            - transaction_row: [Id, Date, Time, Type, Amount, Category, Source, Description]
            - delta: positive for INCOME, negative for EXPENSE
            - timestamp: formatted timestamp string
    
    Raises:
        ValueError: If amount is invalid, balance insufficient, or validation fails
    """
    try:
        # Convert amount to float to validate it's a valid number
        amount = float(amount)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid amount: {amount}. Please provide a valid number.")
    
    # Validate amount is positive
    if amount <= 0:
        raise ValueError(f"Amount must be positive. Got: {amount}")
    
    # For EXPENSE: Check if sufficient total balance exists (total balance floor)
    if trans_type == "EXPENSE":
        total_balance = get_total_balance_cached()
        if total_balance < amount:
            raise ValueError(
                f"Insufficient total balance. "
                f"Available: ₹{total_balance:.2f}, Required: ₹{amount:.2f}"
            )
    
    # For EXPENSE: Also check if sufficient balance exists in the specific source
    if trans_type == "EXPENSE":
        current_balance = storage_get_source_balance(source)
        if current_balance < amount:
            raise ValueError(
                f"Insufficient balance in {source}. "
                f"Available: ₹{current_balance:.2f}, Required: ₹{amount:.2f}"
            )
    
    # Generate sequential transaction ID from Google Sheets
    # Example: M01, M02, M03, ...
    transaction_id = get_next_transaction_id()
    
    # Get current date in YYYY-MM-DD format
    current_date = datetime.now().strftime("%Y-%m-%d")
    
    # Get current time in HH:MM format
    current_time = datetime.now().strftime("%H:%M")
    
    # Ensure description is always populated (generate fallback if missing)
    if not description:
        # Generate a short fallback description
        if trans_type == "INCOME":
            description = f"Income received from {source}"
            if category:
                description = f"Income from {category} ({source})"
        elif trans_type == "EXPENSE":
            description = f"Expense from {source}"
            if category:
                description = f"Expense for {category} from {source}"
        else:
            description = f"Transaction from {source}"
    
    # Build the transaction row
    # Format: [Id, Date, Time, Type, Amount, Category, Source, Description]
    transaction_row = [
        transaction_id,              # Id
        current_date,                # Date
        current_time,                # Time
        trans_type or "",            # Type (INCOME/EXPENSE or empty)
        amount,                      # Amount
        category or "",              # Category
        source,                      # Source
        description or ""            # Description
    ]
    
    # Calculate delta for balance update
    # INCOME: positive delta, EXPENSE: negative delta
    delta = amount if trans_type == "INCOME" else -amount
    
    # Timestamp for source balance tracking
    timestamp = f"{current_date} {current_time}"
    
    return transaction_row, delta, timestamp


def commit_transaction(transaction_row, source, delta, timestamp):
    """
    PHASE 2: Commit transaction data to Google Sheets.
    
    This is the ONLY place where Google Sheets are mutated.
    Called only after all validations pass and before Telegram reply.
    
    Args:
        transaction_row: [Id, Date, Time, Type, Amount, Category, Source, Description]
        source (str): Source name
        delta (float): Balance delta (positive for INCOME, negative for EXPENSE)
        timestamp (str): Timestamp string
    
    Returns:
        dict: Transaction result with updated balances
              {
                  "id": "M01",
                  "amount": 1000,
                  "type": "INCOME",
                  "category": "salary",
                  "source": "salary",
                  "description": "Income from salary (salary)",
                  "balance": 1000,
                  "total_balance": 1000
              }
    
    Raises:
        Exception: If there's an error writing to the sheet
    """
    # Add the row to Google Sheet (transaction history)
    add_transaction_row(transaction_row)
    
    # Update source balance
    updated_balance = update_source_balance(source, delta, timestamp)
    
    # Update cached total account balance (MUST use delta, not recalculation)
    from sheets.storage import update_total_balance
    total_balance_value = update_total_balance(delta, timestamp)
    
    # Return success with transaction details and updated balances
    return {
        "id": transaction_row[0],
        "amount": transaction_row[4],
        "type": transaction_row[3],
        "category": transaction_row[5],
        "source": transaction_row[6],
        "description": transaction_row[7],
        "balance": updated_balance,
        "total_balance": total_balance_value
    }


def handle_add_transaction(amount, source, trans_type=None, category=None, description=None):
    """
    Handle adding a new transaction (public API).
    
    Orchestrates the two-phase transaction:
    1. Prepare: validate and build transaction data
    2. Commit: write to Google Sheets
    
    LOGIC:
    - INCOME: Add amount to source balance
    - EXPENSE: Subtract amount from source balance (validate sufficient balance first)
    
    Args:
        amount (float or str): The transaction amount
        source (str): The source of the transaction (e.g., "salary", "savings", "cash")
        trans_type (str, optional): Transaction type - "INCOME" or "EXPENSE"
        category (str, optional): Category (e.g., "groceries", "salary")
        description (str, optional): Additional description
    
    Returns:
        dict: Transaction details including updated balance
              {
                  "id": "M01",
                  "amount": 1000,
                  "type": "INCOME",
                  "category": "salary",
                  "source": "salary",
                  "description": "Income from salary (salary)",
                  "balance": 1000,
                  "total_balance": 1000
              }
    
    Raises:
        ValueError: If amount is invalid or insufficient balance for expense
        Exception: If there's an error writing to the sheet
    """
    # PHASE 1: Prepare transaction (no writes)
    transaction_row, delta, timestamp = prepare_transaction(
        amount=amount,
        source=source,
        trans_type=trans_type,
        category=category,
        description=description
    )
    
    # PHASE 2: Commit transaction to sheets
    return commit_transaction(transaction_row, source, delta, timestamp)


def handle_get_last_transactions(n=5, source=None, month=None):
    """
    Handle fetching and formatting transactions with optional filters.
    
    Args:
        n (int): Maximum number of transactions to retrieve (default: 5)
        source (str, optional): Filter by source name
        month (str, optional): "CURRENT" to filter by current month
    
    Returns:
        str: Formatted table with matching transactions
    
    Raises:
        Exception: If there's an error fetching from the sheet
    """
    # Fetch filtered transactions
    rows = get_filtered_transactions(limit=n, source=source, month=month)
    
    if not rows:
        filter_desc = []
        if source:
            filter_desc.append(f"source '{source}'")
        if month == "CURRENT":
            filter_desc.append("this month")
        
        if filter_desc:
            return f"No transactions found for {' and '.join(filter_desc)}."
        return "No transactions found in the sheet."
    
    # Format as cards
    cards = format_transactions_as_cards(rows)
    
    # Add summary header
    filter_info = []
    if source:
        filter_info.append(f"source: {source}")
    if month == "CURRENT":
        filter_info.append("this month")
    
    if filter_info:
        summary = f"📊 Last {len(rows)} transactions ({', '.join(filter_info)}):\n\n"
    else:
        summary = f"📊 Last {len(rows)} transactions:\n\n"
    
    return summary + cards


def handle_get_source_balance(source):
    """
    Handle fetching the balance for a specific source.
    
    Args:
        source (str): The source name (e.g., "salary", "savings", "cash")
    
    Returns:
        str: Formatted message with the source balance
    
    Raises:
        Exception: If there's an error fetching the balance
    """
    try:
        balance = storage_get_source_balance(source)
        return f"💰 {source.capitalize()} balance: ₹{balance:.2f}"
    except Exception as e:
        print(f"Error fetching source balance: {e}")
        return f"❌ Could not fetch balance for {source}"


def handle_get_total_balance():
    """
    Handle fetching the total account balance (sum of all sources).
    
    Returns:
        str: Formatted message with the total balance
    
    Raises:
        Exception: If there's an error calculating the balance
    """
    try:
        total = get_total_balance_cached()
        return f"💰 Total account balance: ₹{total:.2f}"
    except Exception as e:
        print(f"Error fetching total balance: {e}")
        return "❌ Could not calculate total balance"


def handle_get_active_sources():
    """
    Handle fetching and displaying only sources with balance > 0.
    
    Returns:
        str: Formatted message with active sources and their balances
    
    Raises:
        Exception: If there's an error fetching sources
    """
    try:
        from sheets.storage import get_active_sources
        
        active_sources = get_active_sources(min_balance=0)
        
        if not active_sources:
            return "💼 You currently don't have any active sources with balance."
        
        # Format as bullet list
        message = "💼 Active sources:\n"
        for source_name, balance in active_sources:
            message += f"• {source_name} – ₹{balance:.2f}\n"
        
        return message.rstrip()
    except Exception as e:
        print(f"Error fetching active sources: {e}")
        return "❌ Could not fetch your sources"

def handle_edit_transaction(transaction_id, new_amount):
    """
    Handle editing an existing transaction amount.
    
    ATOMIC OPERATION:
    1. Fetch existing transaction by ID
    2. Validate new amount
    3. Calculate delta (difference)
    4. Validate total balance floor after edit
    5. Update transaction row
    6. Update source balance
    7. Update cached total balance
    
    If ANY step fails, NOTHING is written.
    
    Args:
        transaction_id (str): Transaction ID (e.g., "M03")
        new_amount (float or str): New transaction amount
    
    Returns:
        dict: Edit result with transaction details and updated balances
              {
                  "id": "M03",
                  "old_amount": 1000,
                  "new_amount": 1500,
                  "delta": 500,
                  "type": "INCOME",
                  "source": "salary",
                  "source_balance": 2500,
                  "total_balance": 5500
              }
    
    Raises:
        ValueError: If transaction not found, amount invalid, or balance validation fails
        Exception: If there's an error accessing sheets
    """
    from sheets.storage import get_transaction_by_id, update_transaction_amount as update_tx_amount
    from datetime import datetime
    
    try:
        # Convert and validate new amount
        new_amount = float(new_amount)
        if new_amount <= 0:
            raise ValueError(f"Amount must be positive. Got: {new_amount}")
        
        # STEP 1: Fetch existing transaction
        existing_tx = get_transaction_by_id(transaction_id)
        if not existing_tx:
            raise ValueError(f"Transaction {transaction_id} not found")
        
        # Extract transaction details
        # Format: [Id, Date, Time, Type, Amount, Category, Source, Description]
        old_amount = float(existing_tx[4])
        trans_type = existing_tx[3]
        source = existing_tx[6]
        
        # STEP 2: Calculate delta
        # For INCOME: positive delta means more income
        # For EXPENSE: negative delta means more expense
        if trans_type == "INCOME":
            delta = new_amount - old_amount  # Positive for increase
        else:  # EXPENSE
            delta = -(new_amount - old_amount)  # Negative for more expense
        
        # STEP 3: Validate total balance floor BEFORE update
        current_total = get_total_balance_cached()
        projected_total = current_total + delta
        
        if projected_total < 0:
            raise ValueError(
                f"Cannot edit transaction: would make total balance negative. "
                f"Current: ₹{current_total:.2f}, After edit: ₹{projected_total:.2f}"
            )
        
        # STEP 4: Validate source balance floor BEFORE update (for EXPENSE changes)
        if trans_type == "EXPENSE":
            current_source_balance = storage_get_source_balance(source)
            projected_source = current_source_balance + delta
            
            if projected_source < 0:
                raise ValueError(
                    f"Cannot edit transaction: would make {source} balance negative. "
                    f"Current: ₹{current_source_balance:.2f}, After edit: ₹{projected_source:.2f}"
                )
        
        # STEP 5: Update transaction amount in sheet
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        update_tx_amount(transaction_id, new_amount)
        
        # STEP 6: Update source balance with delta
        updated_source_balance = update_source_balance(source, delta, timestamp)
        
        # STEP 7: Update cached total balance with delta
        from sheets.storage import update_total_balance
        updated_total_balance = update_total_balance(delta, timestamp)
        
        # Return success with details
        return {
            "id": transaction_id,
            "old_amount": old_amount,
            "new_amount": new_amount,
            "delta": delta,
            "type": trans_type,
            "source": source,
            "source_balance": updated_source_balance,
            "total_balance": updated_total_balance
        }
    
    except Exception as e:
        raise


def handle_delete_transaction(transaction_id):
    """
    Handle deleting an existing transaction.
    
    ATOMIC OPERATION (MANDATORY ORDER):
    1. Fetch existing transaction by ID
    2. Calculate reverse delta (opposite of addition)
    3. Validate total balance floor after deletion
    4. Validate source balance floor after deletion
    5. Delete transaction row
    6. Update source balance
    7. Update cached total balance
    
    If ANY step fails, NOTHING is written.
    
    DELTA REVERSAL RULES (CRITICAL):
    - INCOME transaction deleted: delta = -amount (removes money added)
    - EXPENSE transaction deleted: delta = +amount (restores money deducted)
    
    Args:
        transaction_id (str): Transaction ID (e.g., "M03")
    
    Returns:
        dict: Deletion result with transaction details and updated balances
              {
                  "id": "M03",
                  "amount": 1000,
                  "type": "INCOME",
                  "source": "salary",
                  "source_balance": 1500,
                  "total_balance": 3500
              }
    
    Raises:
        ValueError: If transaction not found, or balance validation fails
        Exception: If there's an error accessing sheets
    """
    from sheets.storage import get_transaction_by_id, delete_transaction_by_id as delete_tx
    
    try:
        # STEP 1: Fetch existing transaction
        existing_tx = get_transaction_by_id(transaction_id)
        if not existing_tx:
            raise ValueError(f"Transaction {transaction_id} not found")
        
        # Extract transaction details
        # Format: [Id, Date, Time, Type, Amount, Category, Source, Description]
        amount = float(existing_tx[4])
        trans_type = existing_tx[3]
        source = existing_tx[6]
        
        # STEP 2: Calculate REVERSE delta (opposite of addition)
        # Deleting INCOME removes the money that was added: delta = -amount
        # Deleting EXPENSE restores the money that was deducted: delta = +amount
        if trans_type == "INCOME":
            delta = -amount  # Negative: removes income
        else:  # EXPENSE
            delta = +amount  # Positive: restores expense deduction
        
        # STEP 3: Validate total balance floor BEFORE deletion
        current_total = get_total_balance_cached()
        projected_total = current_total + delta
        
        if projected_total < 0:
            raise ValueError(
                f"Cannot delete transaction: would make total balance negative. "
                f"Current: ₹{current_total:.2f}, After deletion: ₹{projected_total:.2f}"
            )
        
        # STEP 4: Validate source balance floor BEFORE deletion
        current_source_balance = storage_get_source_balance(source)
        projected_source = current_source_balance + delta
        
        if projected_source < 0:
            raise ValueError(
                f"Cannot delete transaction: would make {source} balance negative. "
                f"Current: ₹{current_source_balance:.2f}, After deletion: ₹{projected_source:.2f}"
            )
        
        # STEP 5: Delete transaction row from sheet
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        delete_tx(transaction_id)
        
        # STEP 6: Update source balance with reverse delta
        updated_source_balance = update_source_balance(source, delta, timestamp)
        
        # STEP 7: Update cached total balance with reverse delta
        from sheets.storage import update_total_balance
        updated_total_balance = update_total_balance(delta, timestamp)
        
        # Return success with details
        return {
            "id": transaction_id,
            "amount": amount,
            "type": trans_type,
            "source": source,
            "source_balance": updated_source_balance,
            "total_balance": updated_total_balance
        }
    
    except Exception as e:
        raise
