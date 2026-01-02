"""
LLM client for natural language understanding.
Uses OpenAI-compatible API to parse user intent and generate responses.
"""

import os
import json
import re
import logging
import time
from openai import OpenAI
from llm.prompts import INTENT_PARSER_SYSTEM_PROMPT, ACKNOWLEDGMENT_SYSTEM_PROMPT

# Configure logging
logger = logging.getLogger(__name__)


def extract_json_from_llm_response(text):
    """
    Extract JSON object from LLM response, handling markdown code fences.
    
    LLMs sometimes wrap JSON in markdown code blocks like:
    ```json
    {"key": "value"}
    ```
    
    This function strips those fences and extracts the JSON object.
    
    Args:
        text (str): Raw LLM response text
    
    Returns:
        dict: Parsed JSON object
    
    Raises:
        ValueError: If no valid JSON object is found
    """
    # Strip whitespace
    text = text.strip()
    
    # Remove markdown code fences if present
    # Pattern matches: ```json ... ``` or ``` ... ```
    if text.startswith("```"):
        # Find the first closing ```
        lines = text.split('\n')
        # Remove first line (opening fence)
        lines = lines[1:]
        # Find and remove closing fence
        for i, line in enumerate(lines):
            if line.strip() == "```":
                lines = lines[:i]
                break
        text = '\n'.join(lines).strip()
    
    # Try to find JSON object boundaries { ... }
    # Find the first { and last }
    first_brace = text.find('{')
    last_brace = text.rfind('}')
    
    if first_brace == -1 or last_brace == -1 or first_brace > last_brace:
        raise ValueError(f"No valid JSON object found in text: {text[:100]}...")
    
    # Extract potential JSON string
    json_str = text[first_brace:last_brace + 1]
    
    # Parse JSON
    try:
        return json.loads(json_str)
    except json.JSONDecodeError as e:
        raise ValueError(f"Failed to parse JSON: {e}. Text: {json_str[:200]}...")


def get_openai_client():
    """
    Get an OpenAI-compatible client configured for OpenRouter.
    
    OpenRouter provides access to various open-source models through
    an OpenAI-compatible API interface.
    
    Returns:
        OpenAI: Configured OpenAI client pointing to OpenRouter
    
    Raises:
        ValueError: If OPENAI_API_KEY is not set
    """
    api_key = os.getenv('OPENAI_API_KEY')
    if not api_key:
        raise ValueError("OPENAI_API_KEY environment variable is not set")
    
    # Configure client to use OpenRouter endpoint
    # OpenRouter supports the OpenAI SDK with custom base_url
    return OpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        default_headers={
            "HTTP-Referer": "http://localhost",  # Required by OpenRouter
            "X-Title": "Personal Finance Agent"   # App identifier for OpenRouter
        }
    )


def parse_user_message(user_message):
    """
    Parse user's natural language message into structured JSON intent.
    
    This function sends the user message to the LLM with instructions to:
    - Identify the user's intent (ADD_TRANSACTION or GET_LAST_TRANSACTIONS)
    - Extract transaction details (amount, type, category, source, description)
    - Return structured JSON
    - Request clarification if required fields are missing
    
    Args:
        user_message (str): The user's natural language input
    
    Returns:
        dict: Parsed JSON object with action and extracted fields
              Example: {
                  "action": "ADD_TRANSACTION",
                  "amount": 1000,
                  "type": "INCOME",
                  "source": "salary",
                  "clarification_needed": null
              }
    
    Raises:
        Exception: If LLM call fails or JSON parsing fails
    """
    try:
        client = get_openai_client()
        
        # Call the LLM with system prompt and user message
        start = time.time()
        response = client.chat.completions.create(
            model="mistralai/mistral-7b-instruct",
            messages=[
                {"role": "system", "content": INTENT_PARSER_SYSTEM_PROMPT},
                {"role": "user", "content": user_message}
            ],
            temperature=0.1,  # Low temperature for consistent, deterministic output
            max_tokens=300
        )
        
        llm_duration = time.time() - start
        
        # Extract the response content
        llm_response = response.choices[0].message.content.strip()
        
        logger.debug(f"📋 LLM response ({llm_duration:.2f}s): {repr(llm_response[:100])}")
        
        # Parse JSON safely, handling markdown code fences
        try:
            parsed_json = extract_json_from_llm_response(llm_response)
            logger.debug(f"✅ Parsed intent: {parsed_json.get('action', 'UNKNOWN')}")
            return parsed_json
        except (json.JSONDecodeError, ValueError) as e:
            # Log the raw response only when parsing fails
            logger.warning(f"⚠️ Failed to parse LLM response: {e}")
            logger.debug(f"Raw response: {repr(llm_response)}")
            # Return a fallback response
            return {
                "action": "UNKNOWN",
                "error": "Failed to parse intent",
                "clarification_needed": "I didn't understand that. Could you rephrase?"
            }
    
    except Exception as e:
        logger.error(f"❌ Error calling LLM: {e}", exc_info=True)
        raise


def generate_acknowledgment(transaction_data):
    """
    Generate a natural language acknowledgment message after successful transaction.
    
    Args:
        transaction_data (dict): The transaction details that were added
                                Example: {
                                    "amount": 1000,
                                    "type": "INCOME",
                                    "source": "salary"
                                }
    
    Returns:
        str: A friendly acknowledgment message
             Example: "✅ Added ₹1000 as income from salary."
    
    Raises:
        Exception: If LLM call fails
    """
    try:
        client = get_openai_client()
        
        # Create a user message describing the transaction
        user_message = f"Generate an acknowledgment for this transaction: {json.dumps(transaction_data)}"
        
        # Call the LLM with acknowledgment system prompt
        # Using meta-llama/llama-3.1-8b-instruct: reliable, free, and performant
        response = client.chat.completions.create(
            model="mistralai/mistral-7b-instruct",
            messages=[
                {"role": "system", "content": ACKNOWLEDGMENT_SYSTEM_PROMPT},
                {"role": "user", "content": user_message}
            ],
            temperature=0.3,  # Slightly higher for natural variety
            max_tokens=100
        )
        
        # Extract and return the acknowledgment message
        acknowledgment = response.choices[0].message.content.strip()
        return acknowledgment
    
    except Exception as e:
        print(f"Error generating acknowledgment: {e}")
        # Return a fallback message if LLM fails
        return f"✅ Transaction added successfully!"
