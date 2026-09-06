"""
Thin wrapper around Meta's WhatsApp Cloud API. Two responsibilities:
  1. send_whatsapp_text(to, body) -- outbound messages (e.g. "you've been matched")
  2. normalize_whatsapp_number(raw) -- so a number typed into the app as
     "0771234567" and a number Meta sends us as "263771234567" are recognized
     as the same assistant.

Needs these in your .env once you have a Meta Business + WhatsApp app set up:
  WHATSAPP_ACCESS_TOKEN     -- permanent or long-lived token from Meta
  WHATSAPP_PHONE_NUMBER_ID  -- the "Phone number ID" (not the phone number itself)
  WHATSAPP_VERIFY_TOKEN     -- a string you make up, used only for the webhook handshake
"""
import os
import requests

GRAPH_API_VERSION = "v20.0"
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "dev-verify-token-change-me")

# Zimbabwe country code, used to expand local-format numbers like "0771234567".
# Change this (or make it smarter) if assistants outside Zimbabwe sign up.
DEFAULT_COUNTRY_CODE = "263"


def normalize_whatsapp_number(raw):
    """Best-effort normalize to bare E.164 digits with no '+', e.g. '263771234567'.
    Returns None if raw is empty/unusable."""
    if not raw:
        return None
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None
    if digits.startswith("0"):
        # local format: 0771234567 -> 263771234567
        return DEFAULT_COUNTRY_CODE + digits[1:]
    if digits.startswith(DEFAULT_COUNTRY_CODE):
        return digits
    # already looks like it has *some* country code on it -- leave as-is
    return digits


def send_whatsapp_text(to, body):
    """Send a free-form text message. Only works within Meta's 24-hour customer
    service window (i.e. the assistant messaged the bot recently) -- for
    messages outside that window you need a pre-approved template instead.
    Returns True on success, False on failure (never raises -- a WhatsApp
    outage should never break the match/request flow itself)."""
    if not WHATSAPP_ACCESS_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print(f"[whatsapp] not configured -- would have sent to {to}: {body}")
        return False

    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=10)
        if resp.status_code >= 300:
            print(f"[whatsapp] send failed ({resp.status_code}): {resp.text}")
            return False
        return True
    except requests.RequestException as e:
        print(f"[whatsapp] send error: {e}")
        return False
