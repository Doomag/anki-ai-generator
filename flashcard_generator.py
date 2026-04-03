import requests
import json
import sys
import re
import os
import subprocess
import platform # Added for OS detection

# Configuration for Gemini API
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
GEMINI_MODEL = "gemini-2.5-flash" # Using the flash model as requested, or can be adjusted

def discover_anki_url():
    """
    Tests multiple endpoints to discover the AnkiConnect URL.
    Attempts http://localhost:8765, then (if Linux) the WSL gateway IP.
    Returns the first URL that successfully connects.
    Raises a critical error if no AnkiConnect instance is found.
    """
    anki_connect_urls_to_test = [
        "http://localhost:8765"
    ]

    # Check if OS is Linux to attempt gateway IP discovery
    if platform.system() == "Linux":
        try:
            # Execute the command to find gateway IP
            result = subprocess.run(['ip', 'route', 'show', 'default'], capture_output=True, text=True, check=True, timeout=5)
            output = result.stdout.strip()
            parts = output.split()
            if len(parts) >= 3 and parts[0] == 'default' and parts[1] == 'via':
                gateway_ip = parts[2]
                wsl_anki_url = f"http://{gateway_ip}:8765"
                print(f"Detected potential WSL Gateway IP for AnkiConnect: {gateway_ip}", file=sys.stderr)
                anki_connect_urls_to_test.append(wsl_anki_url)
            else:
                print(f"Warning: Could not parse default gateway from 'ip route show default' output: '{output}'.", file=sys.stderr)
        except FileNotFoundError:
            print("Error: 'ip' command not found. Ensure iproute2 is installed to enable WSL gateway discovery.", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            print(f"Error executing 'ip route show default': {e.stderr.strip()}.", file=sys.stderr)
        except subprocess.TimeoutExpired:
            print("Error: 'ip route show default' command timed out.", file=sys.stderr)
        except Exception as e:
            print(f"An unexpected error occurred during gateway IP discovery: {e}.", file=sys.stderr)

    for url in anki_connect_urls_to_test:
        print(f"Attempting to connect to AnkiConnect at {url}...", file=sys.stderr)
        try:
            # Send a simple GET request to the root with a 1-second timeout
            response = requests.get(url, timeout=1)
            response.raise_for_status() # Raise for HTTP errors
            print(f"Successfully connected to AnkiConnect at {url}.", file=sys.stderr)
            return url
        except requests.exceptions.ConnectionError:
            print(f"Connection to {url} failed.", file=sys.stderr)
        except requests.exceptions.Timeout:
            print(f"Connection to {url} timed out after 1 second.", file=sys.stderr)
        except requests.exceptions.RequestException as e:
            print(f"HTTP error or other request issue at {url}: {e}", file=sys.stderr)

    print("\nCRITICAL ERROR: Could not connect to AnkiConnect at any known endpoint.", file=sys.stderr)
    print("Please ensure Anki is running and AnkiConnect is installed and enabled (Tools -> Add-ons -> AnkiConnect).", file=sys.stderr)
    print("If running Anki in WSL/Docker, check network configuration.", file=sys.stderr)
    sys.exit(1) # Exit critically if AnkiConnect is not found

# Dynamically set AnkiConnect URL
ANKICONNECT_URL = discover_anki_url()

def anki_request(action, **params):
    """
    Sends a request to AnkiConnect and returns the result.
    Handles basic error reporting.
    """
    payload = {
        "action": action,
        "version": 6,  # AnkiConnect API version
        "params": params,
    }
    try:
        response = requests.post(ANKICONNECT_URL, json=payload)
        response.raise_for_status()  # Raise an exception for HTTP errors (4xx or 5xx)
        result = response.json()
        if result.get('error'):
            print(f"AnkiConnect Error for action '{action}': {result['error']}", file=sys.stderr)
            return None
        return result.get('result')
    except requests.exceptions.ConnectionError:
        print(f"Error: Could not connect to AnkiConnect at {ANKICONNECT_URL}.", file=sys.stderr)
        print("Please ensure Anki is running and AnkiConnect is installed and enabled.", file=sys.stderr)
        return None
    except requests.exceptions.RequestException as e:
        print(f"AnkiConnect Request Error for action '{action}': {e}", file=sys.stderr)
        return None
    except json.JSONDecodeError:
        print(f"Error: AnkiConnect returned an invalid JSON response for action '{action}'.", file=sys.stderr)
        return None

def create_anki_deck(deck_name):
    """
    Creates a new deck in Anki.
    """
    print(f"Attempting to create Anki deck: '{deck_name}'...")
    result = anki_request("createDeck", deck=deck_name)
    if result is not None:
        print(f"Successfully created deck: '{deck_name}'.")
        return True
    else:
        print(f"Failed to create deck: '{deck_name}'.")
        return False

def add_anki_note(deck_name, front, back):
    """
    Adds a single note to the specified Anki deck.
    """
    note = {
        "deckName": deck_name,
        "modelName": "Basic", # Basic model has "Front" and "Back" fields
        "fields": {
            "Front": front,
            "Back": back,
        },
        "options": {
            "allowDuplicate": False,
        },
        "tags": ["flashcard_generator"],
    }
    result = anki_request("addNote", note=note)
    if result is not None:
        return True
    return False

def generate_flashcards_with_gemini(topic, batch_size):
    """
    Sends a request to the Google Gemini REST API to generate a batch of flashcards and parses the response.
    """
    if not GEMINI_API_KEY:
        print("Error: GEMINI_API_KEY environment variable not set.", file=sys.stderr)
        return None

    prompt_template = f"""
    YOU ARE AN EXPERT FLASHCARD GENERATOR.
    Generate exactly {batch_size} flashcards about {topic}.
    Your entire response MUST be a strict JSON array of objects, and NOTHING ELSE.
    EACH object in the array MUST have a 'front' key for the question and a 'back' key for the answer.
    DO NOT include any conversational text, markdown formatting (like ```json), explanations, or introductory/concluding remarks.
    Example format:
    [
      {{"front": "Question 1", "back": "Answer 1"}},
      {{"front": "Question 2", "back": "Answer 2"}}
    ]
    ENSURE the output is a parseable JSON array and ONLY a JSON array.
    """

    headers = {
        "Content-Type": "application/json",
    }
    params = {
        "key": GEMINI_API_KEY
    }

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt_template.strip()}
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json", # Request JSON format directly
            "temperature": 0.7, # A bit of creativity, but not too wild
        },
        "safetySettings": [ # Minimal safety settings to allow content generation, adjust as needed
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
        ]
    }

    full_response_content = ""
    try:
        response = requests.post(GEMINI_URL, headers=headers, params=params, json=payload, timeout=60)
        response.raise_for_status() # Raise an exception for HTTP errors (4xx or 5xx)
        
        response_data = response.json()
        
        # Gemini API returns content in candidates[0].content.parts[0].text
        if response_data and response_data.get("candidates"):
            first_candidate = response_data["candidates"][0]
            if first_candidate.get("content") and first_candidate["content"].get("parts"):
                full_response_content = first_candidate["content"]["parts"][0].get("text", "")
        else:
            print(f"Error: Gemini API response missing 'candidates' or content. Raw response: {response.text}", file=sys.stderr)
            return None

    except requests.exceptions.ConnectionError:
        print(f"Error: Could not connect to Gemini API at {GEMINI_URL}.", file=sys.stderr)
        print("Please check your internet connection.", file=sys.stderr)
        return None
    except requests.exceptions.Timeout:
        print(f"Error: Gemini API request timed out after 60 seconds.", file=sys.stderr)
        return None
    except requests.exceptions.RequestException as e:
        print(f"Gemini API Request Error: {e}", file=sys.stderr)
        return None
    except json.JSONDecodeError:
        print(f"Error: Gemini API returned an invalid JSON response. Raw response: {response.text}", file=sys.stderr)
        return None

    if not full_response_content.strip():
        print("Error: Gemini API returned an empty or unparseable response.", file=sys.stderr)
        return None

    try:
        cleaned_response_content = full_response_content.strip()
        # Use regex to strip any markdown code blocks (e.g., ```json ... ```)
        # This handles potential leading/trailing whitespace and different capitalization of 'json'
        cleaned_response_content = re.sub(r'```json\s*', '', cleaned_response_content, count=1, flags=re.IGNORECASE)
        cleaned_response_content = re.sub(r'\s*```$', '', cleaned_response_content, count=1)
        cleaned_response_content = cleaned_response_content.strip() # Re-strip after regex cleaning

        flashcards = []
        
        # Heuristic for the malformed dictionary with duplicate keys (user's latest error)
        # This needs to be done *before* json.loads, as json.loads silently overwrites duplicate keys.
        # Check if there are multiple occurrences of '"front":' indicating multiple cards in a flat dict.
        # This is a heuristic that assumes the AI is trying to output multiple Q&A pairs
        # but wrapping them incorrectly in a single object with duplicate keys.
        front_key_count = cleaned_response_content.count('"front":')
        if cleaned_response_content.startswith('{') and cleaned_response_content.endswith('}') and front_key_count > 1:
            print(f"Warning: Detected potential malformed flat JSON with {front_key_count} 'front' keys. Attempting specific extraction.", file=sys.stderr)
            # Use regex to extract all "front": "..." and "back": "..." pairs.
            # This pattern assumes values are enclosed in double quotes and don't contain escaped quotes.
            pattern = r'"front":\s*"(?P<front>[^"]*)",\s*"back":\s*"(?P<back>[^"]*)"'
            matches = re.findall(pattern, cleaned_response_content)
            if matches:
                flashcards = [{"front": m[0], "back": m[1]} for m in matches]
                print("Successfully extracted flashcards using regex heuristic.", file=sys.stderr)
            else:
                print("Regex heuristic did not yield flashcards. Attempting general JSON parsing.", file=sys.stderr)
            
        # Only attempt json.loads if flashcards haven't been successfully extracted by heuristic.
        if not flashcards:
            parsed_data = json.loads(cleaned_response_content)

            if isinstance(parsed_data, list):
                # Case 1: Direct list of flashcards (ideal)
                flashcards = parsed_data
            elif isinstance(parsed_data, dict):
                if "flashcards" in parsed_data and isinstance(parsed_data["flashcards"], list):
                    # Case 2: Dictionary with a 'flashcards' key containing a list
                    flashcards = parsed_data["flashcards"]
                elif "front" in parsed_data and "back" in parsed_data:
                    # Case 3: Single flashcard object (json.loads would yield this if only one card).
                    # This implies the prompt wasn't followed for a list, but it's a single card.
                    flashcards = [parsed_data]
                else:
                    raise ValueError("AI response is a dictionary but not in an expected flashcard format.")
            else:
                raise ValueError("AI response is not a list, dict, or recognized flashcard format.")
        
        # Final validation
        if not flashcards: # If still no flashcards after all parsing attempts
            raise ValueError("Could not extract any flashcards from the AI response.")

        for card in flashcards:
            if not isinstance(card, dict) or "front" not in card or "back" not in card:
                raise ValueError("Extracted flashcard object missing 'front' or 'back' keys or is not a dictionary.")
        print("Successfully parsed flashcards from Gemini.")
        return flashcards

    except json.JSONDecodeError:
        # This will be hit if the content is not valid JSON at all and heuristics failed.
        print(f"Error: Gemini returned invalid JSON or could not be parsed after cleaning and heuristics.", file=sys.stderr)
        print(f"Raw response content: {full_response_content}", file=sys.stderr)
        return None
    except ValueError as e:
        print(f"Error: Invalid flashcard format from Gemini: {e}", file=sys.stderr)
        print(f"Raw response content: {full_response_content}", file=sys.stderr)
        return None

def main():
    """
    Main function to run the CLI tool.
    """
    print("--- Anki Flashcard Generator (using Gemini) ---")

    deck_name = input("Enter the Anki Deck Name: ").strip()
    if not deck_name:
        print("Deck Name cannot be empty. Exiting.", file=sys.stderr)
        sys.exit(1)

    topic = input("Enter the topic for your flashcards: ").strip()
    if not topic:
        print("Topic cannot be empty. Exiting.", file=sys.stderr)
        sys.exit(1)

    while True:
        try:
            num_cards_str = input("Enter the number of flashcards to generate: ").strip()
            num_cards = int(num_cards_str)
            if num_cards <= 0:
                print("Number of cards must be a positive integer.")
                continue
            break
        except ValueError:
            print("Invalid input. Please enter a number for the count of cards.")

    # 1. Generate flashcards from Ollama in batches
    all_flashcards = []
    generated_count = 0
    batch_number = 0
    max_cards_per_batch = 5
    consecutive_failures = 0
    MAX_CONSECUTIVE_FAILURES = 3

    print(f"\nRequesting a total of {num_cards} flashcards about '{topic}' from Gemini ({GEMINI_MODEL})...")

    while generated_count < num_cards:
        batch_number += 1
        cards_needed_in_this_batch = min(max_cards_per_batch, num_cards - generated_count)
        
        print(f"\n--- Batch {batch_number} ---")
        print(f"Generating {cards_needed_in_this_batch} flashcards for this batch (total generated so far: {generated_count}/{num_cards})...")

        batch_flashcards = generate_flashcards_with_gemini(topic, cards_needed_in_this_batch)
        
        if batch_flashcards:
            valid_new_cards = []
            for card in batch_flashcards:
                # Only add cards if we still need more, to prevent over-generating if LLM provides too many
                if generated_count + len(valid_new_cards) < num_cards:
                    valid_new_cards.append(card)
            
            all_flashcards.extend(valid_new_cards)
            generated_count = len(all_flashcards)
            consecutive_failures = 0 # Reset failure counter on success
            print(f"Batch {batch_number} successfully generated {len(valid_new_cards)} valid flashcards. Total: {generated_count}/{num_cards}.")
        else:
            consecutive_failures += 1
            print(f"Warning: Batch {batch_number} failed to generate cards or returned empty. Consecutive failures: {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}", file=sys.stderr)
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                print("Error: Too many consecutive failures generating flashcards. Exiting batching process.", file=sys.stderr)
                break
            # Optional: Add a short delay here to avoid hammering the LLM on failures
            # import time; time.sleep(1)

    if generated_count == 0:
        print("Failed to generate any flashcards after multiple attempts. Exiting.", file=sys.stderr)
        sys.exit(1)
    elif generated_count < num_cards:
        print(f"Warning: Could not generate all requested flashcards. Generated {generated_count} out of {num_cards}.", file=sys.stderr)
    else:
        print(f"Successfully generated all {generated_count} flashcards.")

    # 2. Create Anki deck
    if not create_anki_deck(deck_name):
        print("Failed to create Anki deck. Exiting.", file=sys.stderr)
        sys.exit(1)

    # 3. Add notes to the deck
    print(f"\nAdding {len(all_flashcards)} flashcards to Anki deck '{deck_name}'...")
    successful_adds = 0
    for i, card in enumerate(all_flashcards):
        front = card.get("front", f"Card {i+1} Front (Error)")
        back = card.get("back", f"Card {i+1} Back (Error)")
        if add_anki_note(deck_name, front, back):
            print(f"  [{i+1}/{len(all_flashcards)}] Added card: '{front[:50]}...'")
            successful_adds += 1
        else:
            print(f"  [{i+1}/{len(all_flashcards)}] Failed to add card: '{front[:50]}...'", file=sys.stderr)

    print(f"\n--- Generation Complete ---")
    print(f"Successfully added {successful_adds} out of {len(all_flashcards)} flashcards to Anki deck '{deck_name}'.")
    if successful_adds < len(all_flashcards):
        print("Some cards might have failed to add. Check AnkiConnect logs for details.", file=sys.stderr)

if __name__ == "__main__":
    main()
