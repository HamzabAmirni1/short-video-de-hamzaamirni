import sys
import os
import requests
import json
import base64
from config import get_nanobanana2_api_key, get_nanobanana2_api_base_url, get_nanobanana2_model, get_nanobanana2_aspect_ratio

api_key = get_nanobanana2_api_key()
base_url = get_nanobanana2_api_base_url().rstrip("/")
model = get_nanobanana2_model()
aspect_ratio = get_nanobanana2_aspect_ratio()

print(f"Using API Key: {api_key[:5]}...{api_key[-4:]}")
print(f"Base URL: {base_url}")
print(f"Model: {model}")

endpoint = f"{base_url}/models/{model}:generateContent"
payload = {
    "contents": [{"parts": [{"text": "A beautiful sunset"}]}],
    "generationConfig": {
        "responseModalities": ["IMAGE"],
        "imageConfig": {"aspectRatio": aspect_ratio},
    },
}

try:
    response = requests.post(
        endpoint,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=300
    )
    print(f"Status Code: {response.status_code}")
    if response.status_code != 200:
        print(f"Response Body: {response.text}")
    else:
        print("Success!")
        body = response.json()
        print(f"Body keys: {body.keys()}")
except Exception as e:
    print(f"Error: {e}")
