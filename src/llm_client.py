import base64
import json
import os
import urllib.request
from urllib.parse import quote, urlparse


def uses_gemini_native():
    base_url = os.getenv(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"
    )
    return urlparse(base_url).hostname == "generativelanguage.googleapis.com"


def generate_gemini(
    system_instruction, contents, function_declarations=None, json_output=False, timeout=20
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None

    model = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + quote(model, safe="")
        + ":generateContent"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": contents,
        "generationConfig": {"temperature": 0},
    }
    if function_declarations:
        payload["tools"] = [{"functionDeclarations": function_declarations}]
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
    if json_output:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def transcribe_gemini(audio_bytes, mime_type):
    if not os.getenv("GEMINI_API_KEY"):
        raise ValueError("Gemini API key is not configured.")
    if not uses_gemini_native():
        raise ValueError("Gemini native API is not configured.")

    data = generate_gemini(
        "Transcribe speech exactly. Return only the words spoken, in the original language. "
        "Do not answer the speaker or add commentary.",
        [{
            "role": "user",
            "parts": [
                {"text": "Transcribe this audio."},
                {
                    "inlineData": {
                        "mimeType": mime_type,
                        "data": base64.b64encode(audio_bytes).decode("ascii"),
                    }
                },
            ],
        }],
        timeout=60,
    )
    if not isinstance(data, dict):
        raise ValueError("Gemini returned no transcription response.")
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("Gemini returned no transcription candidate.")
    candidate = candidates[0]
    if not isinstance(candidate, dict) or not isinstance(candidate.get("content"), dict):
        raise ValueError("Gemini returned an invalid transcription candidate.")
    parts = candidate["content"].get("parts", [])
    transcript = "".join(
        part.get("text", "") for part in parts if isinstance(part, dict)
    ).strip()
    if not transcript:
        raise ValueError("Gemini returned an empty transcript.")
    return transcript
