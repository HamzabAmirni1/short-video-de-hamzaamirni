import sys
import os

# Assuming we are in the src directory
import requests
import json
from config import get_nanobanana2_api_key, get_nanobanana2_api_base_url

api_key = get_nanobanana2_api_key()
base_url = get_nanobanana2_api_base_url().rstrip("/")

print(f"Using API Key: {api_key[:5]}...{api_key[-4:]}")
print(f"Base URL: {base_url}")

endpoint = f"{base_url}/models"
try:
    response = requests.get(
        endpoint,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        timeout=30
    )
    print(f"Status Code: {response.status_code}")
    if response.status_code == 200:
        models = response.json().get('models', [])
        for m in models:
            print(f"- {m['name']}")
    else:
        print(f"Response: {response.text}")
except Exception as e:
    print(f"Error: {e}")
