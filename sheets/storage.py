"""
Google Sheets storage layer.
Handles all interactions with the Personal_Finance_Transactions sheet
and Source_Balances sheet.

Performance optimizations:
- Singleton-style caching for gspread client and worksheets
- Reduces repeated auth and worksheet open calls
"""

import os
import json
import gspread
import logging
import time
from google.oauth2.service_account import Credentials

# Configure logging
logger = logging.getLogger(__name__)

# SINGLETON CACHE: Created once per process, reused across all requests
_gspread_client = None
_transactions_sheet = None
_source_balances_sheet = None
_account_summary_sheet = None


def get_google_sheet_name():
    """
    Get the Google Sheet name from environment variable with fallback.
    
    Returns:
        str: The Google Sheet name from GOOGLE_SHEET_NAME env var or default
    """
    return os.getenv('GOOGLE_SHEET_NAME', 'Personal_Finance_Transactions')



def get_gspread_client():
    """
    Get an authorized gspread client (cached).
    
    Loads Google credentials from GOOGLE_SERVICE_ACCOUNT_JSON environment variable.
    Falls back to service_account.json file if env var is not set.
    
    Returns:
        gspread.Client: Authorized gspread client
    
    Raises:
        ValueError: If credentials cannot be loaded from env or file
    """
    global _gspread_client
    
    if _gspread_client is not None:
        return _gspread_client
    
    logger.info("🔐 Initializing gspread client (first time only)...")
    start = time.time()
    
    # Define the scopes required for Google Sheets and Drive access
    scopes = [
        'https://www.googleapis.com/auth/spreadsheets',
        'https://www.googleapis.com/auth/drive'
    ]
    
    # Try to load credentials from environment variable first (production)
    service_account_json = os.getenv('GOOGLE_SERVICE_ACCOUNT_JSON')
    
    if service_account_json:
        logger.debug("Loading credentials from GOOGLE_SERVICE_ACCOUNT_JSON env variable")
        try:
            service_account_info = json.loads(service_account_json)
            credentials = Credentials.from_service_account_info(
                service_account_info,
                scopes=scopes
            )
        except (json.JSONDecodeError, ValueError) as e:
            raise ValueError(f"Invalid GOOGLE_SERVICE_ACCOUNT_JSON format: {e}")
    else:
        # Fallback to file for local development (backward compatibility)
        logger.debug("Loading credentials from service_account.json file (fallback)")
        try:
            credentials = Credentials.from_service_account_file(
                'service_account.json',
                scopes=scopes
            )
        except FileNotFoundError:
            raise ValueError(
                "Neither GOOGLE_SERVICE_ACCOUNT_JSON env var nor service_account.json file found. "
                "Set GOOGLE_SERVICE_ACCOUNT_JSON environment variable for production."
            )
    
    # Authorize and create a client
    _gspread_client = gspread.authorize(credentials)
    
    logger.info(f"✅ gspread client initialized in {time.time() - start:.2f}s")
    return _gspread_client


def connect_to_sheet():
    """
    Connect to Google Sheets using service account credentials (cached).
    
    Returns:
        gspread.Worksheet: The first worksheet of the configured sheet
    
    Raises:
        Exception: If authentication fails or sheet cannot be opened
    """
    global _transactions_sheet
    
    if _transactions_sheet is not None:
        return _transactions_sheet
    
    sheet_name = get_google_sheet_name()
    logger.info(f"📊 Opening {sheet_name} sheet (first time only)...")
    start = time.time()
    
    client = get_gspread_client()
    
    # Open the Google Sheet by name and get the first worksheet
    _transactions_sheet = client.open(sheet_name).sheet1
    
    logger.info(f"✅ Transactions sheet opened in {time.time() - start:.2f}s")
    return _transactions_sheet


def connect_to_source_balances_sheet():
    """
    Connect to the Source_Balances worksheet (cached).
    Creates the worksheet if it doesn't exist.
    
    Returns:
        gspread.Worksheet: The Source_Balances worksheet
    
    Raises:
        Exception: If authentication fails or sheet cannot be accessed
    """
    global _source_balances_sheet
    
    if _source_balances_sheet is not None:
        return _source_balances_sheet
    
    logger.info("💰 Opening Source_Balances sheet (first time only)...")
    start = time.time()
    
    client = get_gspread_client()
    sheet_name = get_google_sheet_name()
    spreadsheet = client.open(sheet_name)
    
    try:
        # Try to get existing Source_Balances worksheet
        _source_balances_sheet = spreadsheet.worksheet('Source_Balances')
    except gspread.exceptions.WorksheetNotFound:
        # Create the worksheet if it doesn't exist
        logger.warning("Creating Source_Balances worksheet (doesn't exist)")
        _source_balances_sheet = spreadsheet.add_worksheet(title='Source_Balances', rows=100, cols=3)
        # Add headers
        _source_balances_sheet.append_row(['Source', 'Balance', 'Last_Updated'])
    
    logger.info(f"✅ Source_Balances sheet opened in {time.time() - start:.2f}s")
    return _source_balances_sheet


def connect_to_account_summary_sheet():
    """
    Connect to the Account_Summary worksheet (cached).
    Creates the worksheet if it doesn't exist with default total_balance of 0.
    
    Returns:
        gspread.Worksheet: The Account_Summary worksheet
    
    Raises:
        Exception: If authentication fails or sheet cannot be accessed
    """
    global _account_summary_sheet
    
    if _account_summary_sheet is not None:
        return _account_summary_sheet
    
    logger.info("📊 Opening Account_Summary sheet (first time only)...")
    start = time.time()
    
    client = get_gspread_client()
    sheet_name = get_google_sheet_name()
    spreadsheet = client.open(sheet_name)
    
    try:
        # Try to get existing Account_Summary worksheet
        _account_summary_sheet = spreadsheet.worksheet('Account_Summary')
    except gspread.exceptions.WorksheetNotFound:
        # Create the worksheet if it doesn't exist
        logger.warning("Creating Account_Summary worksheet (doesn't exist)")
        _account_summary_sheet = spreadsheet.add_worksheet(title='Account_Summary', rows=10, cols=2)
        # Add headers and default data
        _account_summary_sheet.append_row(['Key', 'Value'])
        _account_summary_sheet.append_row(['total_balance', '0'])
        _account_summary_sheet.append_row(['last_updated', ''])
    
    logger.info(f"✅ Account_Summary sheet opened in {time.time() - start:.2f}s")
    return _account_summary_sheet


def get_next_transaction_id():
    """
    Generate the next sequential transaction ID by reading the last transaction
    from Google Sheets.
    
    Transaction IDs are in format: M01, M02, M03, ...
    
    Returns:
        str: Next sequential transaction ID (e.g., "M01", "M07", "M12")
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        sheet = connect_to_sheet()
        all_rows = sheet.get_all_values()
        
        # If only header exists or sheet is empty, return M01
        if len(all_rows) <= 1:
            logger.info("No transactions found, starting with M01")
            return "M01"
        
        # Get the last transaction row
        last_row = all_rows[-1]
        
        # Extract ID from first column
        if len(last_row) > 0 and last_row[0]:
            last_id = last_row[0]
            
            # Extract numeric part (handles M01, M02, etc.)
            try:
                # Remove 'M' prefix and convert to int
                numeric_part = int(last_id[1:])
                # Increment and format with zero padding
                next_id = f"M{numeric_part + 1:02d}"
                logger.info(f"Generated next transaction ID: {next_id}")
                return next_id
            except (ValueError, IndexError):
                # Malformed ID, log warning and start fresh
                logger.warning(f"Malformed transaction ID '{last_id}', starting with M01")
                return "M01"
        else:
            # Empty ID column, start fresh
            logger.warning("Empty ID in last row, starting with M01")
            return "M01"
    
    except Exception as e:
        logger.error(f"Error generating transaction ID: {e}")
        raise


def add_transaction_row(row_data):
    """
    Append a transaction row to the Google Sheet.
    
    Args:
        row_data (list): A list containing transaction data in column order:
                        [Id, Date, Time, Type, Amount, Category, Source, Description]
    
    Returns:
        bool: True if row was added successfully
    
    Raises:
        Exception: If there's an error connecting to the sheet or appending data
    """
    try:
        sheet = connect_to_sheet()
        sheet.append_row(row_data)
        return True
    except Exception as e:
        logger.error(f"Error adding transaction row: {e}")
        raise


def get_last_n_rows(n):
    """
    Fetch the last n transaction rows from the Google Sheet (excluding header).
    
    Args:
        n (int): Number of rows to retrieve
    
    Returns:
        list: A list of lists, where each inner list is a row
              Returns empty list if no data rows exist
    
    Raises:
        Exception: If there's an error connecting to the sheet or fetching data
    """
    try:
        sheet = connect_to_sheet()
        
        # Get all values from the sheet
        all_rows = sheet.get_all_values()
        
        # Skip the header row (first row) and return the last n rows
        # If we have fewer than n+1 rows (header + data), return all data rows
        if len(all_rows) <= 1:
            return []  # Only header exists, no data
        
        data_rows = all_rows[1:]  # Skip header
        
        # Return the last n rows (or all rows if fewer than n exist)
        return data_rows[-n:] if len(data_rows) >= n else data_rows
    
    except Exception as e:
        logger.error(f"Error fetching transactions: {e}")
        raise


def get_filtered_transactions(limit=None, source=None, month=None):
    """
    Fetch filtered transactions from Google Sheet.
    
    Args:
        limit (int, optional): Maximum number of transactions to return
        source (str, optional): Filter by source name (case-insensitive)
        month (str, optional): "CURRENT" to filter by current month
    
    Returns:
        list: A list of transaction rows matching the filters
              Format: [Id, Date, Time, Type, Amount, Category, Source, Description]
              Returns empty list if no matching transactions exist
    
    Raises:
        Exception: If there's an error connecting to the sheet or fetching data
    """
    try:
        from datetime import datetime
        
        sheet = connect_to_sheet()
        all_rows = sheet.get_all_values()
        
        # If only header or empty, return empty list
        if len(all_rows) <= 1:
            return []
        
        # Skip header row
        data_rows = all_rows[1:]
        filtered_rows = []
        
        # Get current month for filtering (format: YYYY-MM)
        current_month = None
        if month == "CURRENT":
            current_month = datetime.now().strftime("%Y-%m")
        
        # Apply filters
        for row in data_rows:
            # Skip empty rows
            if not row or len(row) < 7:
                continue
            
            # Filter by source (column 6)
            if source and len(row) > 6:
                row_source = row[6].strip().lower()
                if row_source != source.lower():
                    continue
            
            # Filter by current month (column 1: Date in YYYY-MM-DD format)
            if current_month and len(row) > 1:
                row_date = row[1].strip()
                if not row_date.startswith(current_month):
                    continue
            
            filtered_rows.append(row)
        
        # Apply limit (get last N rows if limit specified)
        if limit and limit > 0:
            filtered_rows = filtered_rows[-limit:]
        
        return filtered_rows
    
    except Exception as e:
        logger.error(f"Error fetching filtered transactions: {e}")
        raise


def get_source_balance(source):
    """
    Get the current balance for a specific source.
    
    Args:
        source (str): The source name (e.g., "salary", "savings", "cash")
    
    Returns:
        float: Current balance for the source (0 if source doesn't exist)
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_source_balances_sheet()
        
        # Get all values
        all_rows = worksheet.get_all_values()
        
        # Skip header and search for source
        for row in all_rows[1:]:
            if len(row) >= 2 and row[0].lower() == source.lower():
                try:
                    return float(row[1])
                except (ValueError, TypeError):
                    return 0.0
        
        # Source not found, return 0
        return 0.0
    
    except Exception as e:
        logger.error(f"Error getting source balance: {e}")
        raise


def update_source_balance(source, delta, timestamp=None):
    """
    Update the balance for a source by adding delta.
    Creates the source row if it doesn't exist.
    
    Args:
        source (str): The source name (e.g., "salary", "savings", "cash")
        delta (float): Amount to add (positive for income, negative for expense)
        timestamp (str, optional): Timestamp for Last_Updated column
    
    Returns:
        float: Updated balance after applying delta
    
    Raises:
        Exception: If there's an error accessing or updating the sheet
    """
    try:
        from datetime import datetime
        
        worksheet = connect_to_source_balances_sheet()
        
        # Get current balance
        current_balance = get_source_balance(source)
        
        # Calculate new balance
        new_balance = current_balance + delta
        
        # Generate timestamp if not provided
        if timestamp is None:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        
        # Get all values to find the row
        all_rows = worksheet.get_all_values()
        
        # Search for existing source row
        row_index = None
        for idx, row in enumerate(all_rows[1:], start=2):  # Start at 2 (skip header)
            if len(row) >= 1 and row[0].lower() == source.lower():
                row_index = idx
                break
        
        if row_index:
            # Update existing row
            worksheet.update_cell(row_index, 2, new_balance)  # Balance column
            worksheet.update_cell(row_index, 3, timestamp)     # Last_Updated column
        else:
            # Add new row
            worksheet.append_row([source, new_balance, timestamp])
        
        return new_balance
    
    except Exception as e:
        logger.error(f"Error updating source balance: {e}")
        raise


def ensure_source_exists(source, initial_balance=0.0):
    """
    Ensure a source exists in the Source_Balances sheet.
    Creates it with initial_balance if it doesn't exist.
    
    FIXED: Now properly detects existence by scanning rows, not balance checking.
    This avoids the bug where sources with zero balance were incorrectly detected.
    
    Args:
        source (str): The source name
        initial_balance (float): Initial balance if creating new source
    
    Returns:
        float: Current balance of the source
    """
    from datetime import datetime
    
    worksheet = connect_to_source_balances_sheet()
    all_rows = worksheet.get_all_values()
    
    # Check if source exists by scanning rows (NOT by checking balance)
    exists = any(
        len(row) >= 1 and row[0].lower() == source.lower()
        for row in all_rows[1:]  # Skip header
    )
    
    if not exists:
        # Source doesn't exist - create it
        logger.info(f"Creating new source: {source} with balance {initial_balance}")
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        worksheet.append_row([source, initial_balance, timestamp])
        return initial_balance
    
    # Source exists - return current balance
    return get_source_balance(source)


def get_all_sources():
    """
    Get all available sources from the Source_Balances sheet.
    
    Returns:
        list: List of source names (strings)
              Returns empty list if no sources exist
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_source_balances_sheet()
        
        # Get all values
        all_rows = worksheet.get_all_values()
        
        # Skip header and extract source names
        sources = []
        for row in all_rows[1:]:
            if len(row) >= 1 and row[0].strip():
                sources.append(row[0].strip())
        
        return sources
    
    except Exception as e:
        logger.error(f"Error fetching available sources: {e}")
        return []


def source_exists(source):
    """
    Check if a source exists in Source_Balances.
    
    Args:
        source (str): The source name to check
    
    Returns:
        bool: True if source exists, False otherwise
    """
    available_sources = get_all_sources()
    return any(s.lower() == source.lower() for s in available_sources)


def create_source(source, initial_balance=0.0):
    """
    Create a new source in Source_Balances.
    Does NOT create if source already exists.
    
    Args:
        source (str): The source name
        initial_balance (float): Initial balance for the source
    
    Returns:
        bool: True if created, False if already exists
    
    Raises:
        Exception: If there's an error writing to the sheet
    """
    try:
        # Check if already exists
        if source_exists(source):
            logger.warning(f"Source '{source}' already exists")
            return False
        
        # Create new source
        from datetime import datetime
        worksheet = connect_to_source_balances_sheet()
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        worksheet.append_row([source, initial_balance, timestamp])
        
        logger.info(f"Created new source: {source} with balance {initial_balance}")
        return True
    
    except Exception as e:
        logger.error(f"Error creating source: {e}")
        raise


def initialize_total_balance_if_missing():
    """
    Ensure Account_Summary sheet exists and has total_balance row.
    Called once at startup to guarantee the sheet is initialized.
    
    Returns:
        float: Current total balance from the sheet
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_account_summary_sheet()
        all_rows = worksheet.get_all_values()
        
        # Check if total_balance row exists
        total_balance = 0.0
        found = False
        for row in all_rows[1:]:  # Skip header
            if len(row) >= 2 and row[0].lower() == 'total_balance':
                try:
                    total_balance = float(row[1])
                    found = True
                    logger.info(f"✅ Account_Summary initialized: total_balance={total_balance}")
                    break
                except (ValueError, TypeError):
                    logger.warning(f"Invalid total_balance value: {row[1]}, resetting to 0")
                    total_balance = 0.0
                    found = True
                    break
        
        if not found:
            # Add total_balance row if missing
            worksheet.append_row(['total_balance', '0'])
            logger.warning("Added missing total_balance row to Account_Summary")
            total_balance = 0.0
        
        return total_balance
    
    except Exception as e:
        logger.error(f"Error initializing total balance: {e}")
        raise


def get_total_balance_cached():
    """
    Get the cached total account balance from Account_Summary sheet.
    
    This is much faster than recalculating from all source balances.
    For consistency, only use this function for reading total balance.
    
    Returns:
        float: Cached total balance (0.0 if sheet is missing)
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_account_summary_sheet()
        all_rows = worksheet.get_all_values()
        
        # Find total_balance row
        for row in all_rows[1:]:  # Skip header
            if len(row) >= 2 and row[0].lower() == 'total_balance':
                try:
                    balance = float(row[1])
                    logger.debug(f"Retrieved cached total_balance: {balance}")
                    return balance
                except (ValueError, TypeError):
                    logger.warning(f"Invalid cached balance: {row[1]}, returning 0")
                    return 0.0
        
        logger.warning("total_balance row not found in Account_Summary, returning 0")
        return 0.0
    
    except Exception as e:
        logger.error(f"Error getting cached total balance: {e}")
        # Fallback: recalculate from source balances
        logger.warning("Falling back to recalculation from source balances")
        return get_total_balance_recalculated()


def update_total_balance(delta, timestamp=None):
    """
    Update the cached total account balance by applying a delta.
    
    This is called ONLY during commit_transaction() for atomicity.
    Do NOT call this function directly outside the commit phase.
    
    Args:
        delta (float): Amount to add (positive or negative)
        timestamp (str, optional): Timestamp for last_updated
    
    Returns:
        float: Updated total balance after applying delta
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        from datetime import datetime
        
        worksheet = connect_to_account_summary_sheet()
        
        if timestamp is None:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        
        # Get all rows
        all_rows = worksheet.get_all_values()
        
        # Find and update total_balance row
        total_balance_row_index = None
        last_updated_row_index = None
        current_balance = 0.0
        
        for idx, row in enumerate(all_rows[1:], start=2):  # Start from row 2 (after header)
            if len(row) >= 2:
                if row[0].lower() == 'total_balance':
                    total_balance_row_index = idx
                    try:
                        current_balance = float(row[1])
                    except (ValueError, TypeError):
                        current_balance = 0.0
                elif row[0].lower() == 'last_updated':
                    last_updated_row_index = idx
        
        # Calculate new balance
        new_balance = current_balance + delta
        
        # Update total_balance row
        if total_balance_row_index:
            worksheet.update_cell(total_balance_row_index, 2, str(new_balance))
        else:
            # Row doesn't exist, append it
            worksheet.append_row(['total_balance', str(new_balance)])
            logger.warning("total_balance row missing, created new one")
        
        # Update last_updated row
        if last_updated_row_index:
            worksheet.update_cell(last_updated_row_index, 2, timestamp)
        else:
            # Row doesn't exist, append it
            worksheet.append_row(['last_updated', timestamp])
        
        logger.info(f"💾 Updated cached total_balance: {current_balance} + {delta} = {new_balance}")
        return new_balance
    
    except Exception as e:
        logger.error(f"Error updating total balance: {e}")
        raise


def get_total_balance_recalculated():
    """
    Fallback function: Recalculate total balance by summing all source balances.
    
    Use this ONLY if Account_Summary is missing or corrupted.
    For normal operations, use get_total_balance_cached().
    
    Returns:
        float: Total balance across all sources (0.0 if no sources exist)
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_source_balances_sheet()
        
        # Get all values
        all_rows = worksheet.get_all_values()
        
        # Skip header and sum all valid numeric balances
        total = 0.0
        for row in all_rows[1:]:
            if len(row) >= 2:
                try:
                    balance = float(row[1])
                    total += balance
                except (ValueError, TypeError):
                    logger.warning(f"Skipping invalid balance value in row: {row}")
                    continue
        
        logger.debug(f"Total balance recalculated: {total}")
        return total
    
    except Exception as e:
        logger.error(f"Error recalculating total balance: {e}")
        raise


def get_total_balance():
    """
    Get the total account balance (uses cached version for performance).
    
    For normal operations, reads from Account_Summary cached total.
    Falls back to recalculation if Account_Summary is missing.
    
    Returns:
        float: Total balance across all sources (0.0 if no sources exist)
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    return get_total_balance_cached()


def get_active_sources(min_balance=0):
    """
    Get all sources with balance > min_balance (default: any with money).
    
    Args:
        min_balance (float): Minimum balance threshold (default: 0)
    
    Returns:
        list: List of tuples [(source_name, balance), ...] sorted by balance descending
              Returns empty list if no active sources
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        worksheet = connect_to_source_balances_sheet()
        
        # Get all values
        all_rows = worksheet.get_all_values()
        
        active_sources = []
        
        # Skip header and find sources with balance > min_balance
        for row in all_rows[1:]:
            if len(row) >= 2:
                source_name = row[0].strip()
                try:
                    balance = float(row[1])
                    if balance > min_balance:
                        active_sources.append((source_name, balance))
                except (ValueError, TypeError):
                    logger.debug(f"Skipping invalid balance for source '{source_name}'")
                    continue
        
        # Sort by balance descending
        active_sources.sort(key=lambda x: x[1], reverse=True)
        
        logger.debug(f"Found {len(active_sources)} active sources (balance > {min_balance})")
        return active_sources
    
    except Exception as e:
        logger.error(f"Error getting active sources: {e}")
        raise


def get_transaction_by_id(transaction_id):
    """
    Fetch a single transaction by its ID.
    
    Args:
        transaction_id (str): The transaction ID (e.g., "M03")
    
    Returns:
        list: Transaction row [Id, Date, Time, Type, Amount, Category, Source, Description]
              Returns None if transaction not found
    
    Raises:
        Exception: If there's an error accessing the sheet
    """
    try:
        sheet = connect_to_sheet()
        all_rows = sheet.get_all_values()
        
        # Skip header and search for transaction ID
        for row in all_rows[1:]:
            if len(row) >= 1 and row[0].strip() == transaction_id:
                logger.debug(f"Found transaction {transaction_id}")
                return row
        
        logger.warning(f"Transaction {transaction_id} not found")
        return None
    
    except Exception as e:
        logger.error(f"Error fetching transaction by ID: {e}")
        raise


def update_transaction_amount(transaction_id, new_amount):
    """
    Update the amount of an existing transaction.
    
    CRITICAL: This ONLY updates the Amount column (column 5).
    Does NOT change: ID, Date, Time, Type, Category, Source, Description
    
    Args:
        transaction_id (str): The transaction ID (e.g., "M03")
        new_amount (float): New transaction amount
    
    Returns:
        bool: True if update successful
    
    Raises:
        ValueError: If transaction not found
        Exception: If there's an error accessing the sheet
    """
    try:
        sheet = connect_to_sheet()
        all_rows = sheet.get_all_values()
        
        # Find the row index for this transaction
        row_index = None
        for idx, row in enumerate(all_rows):
            if len(row) >= 1 and row[0].strip() == transaction_id:
                row_index = idx + 1  # gspread uses 1-based indexing
                break
        
        if not row_index:
            raise ValueError(f"Transaction {transaction_id} not found")
        
        # Update amount column (column 5 = index 4)
        sheet.update_cell(row_index, 5, new_amount)
        logger.info(f"Updated transaction {transaction_id} amount to {new_amount}")
        return True
    
    except Exception as e:
        logger.error(f"Error updating transaction amount: {e}")
        raise


def delete_transaction_by_id(transaction_id):
    """
    Delete a transaction row by its ID from the transactions sheet.
    
    CRITICAL: This ONLY deletes the row.
    Balances MUST be updated separately in the handler (handle_delete_transaction).
    
    Args:
        transaction_id (str): The transaction ID (e.g., "M03")
    
    Returns:
        bool: True if deletion successful
    
    Raises:
        ValueError: If transaction not found
        Exception: If there's an error accessing the sheet
    """
    try:
        sheet = connect_to_sheet()
        all_rows = sheet.get_all_values()
        
        # Find the row index for this transaction
        row_index = None
        for idx, row in enumerate(all_rows):
            if len(row) >= 1 and row[0].strip() == transaction_id:
                row_index = idx + 1  # gspread uses 1-based indexing
                break
        
        if not row_index:
            raise ValueError(f"Transaction {transaction_id} not found")
        
        # Delete the row
        sheet.delete_rows(row_index)
        logger.info(f"Deleted transaction {transaction_id} row")
        return True
    
    except Exception as e:
        logger.error(f"Error deleting transaction: {e}")
        raise
