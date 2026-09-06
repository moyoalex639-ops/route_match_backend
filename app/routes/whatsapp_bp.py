"""
Meta WhatsApp Cloud API webhook. Handles:
  - GET  /whatsapp/webhook  -- one-time verification handshake with Meta
  - POST /whatsapp/webhook  -- every inbound message from assistants

Conversation is intentionally simple/stateless -- no separate "conversation
state" table. An assistant with no `name` yet is treated as mid-onboarding;
anyone with a name is treated as fully registered and can issue commands.
"""
from flask import Blueprint, request, jsonify, current_app

from app.extensions import db
from app.models import Assistant, RideRequest
from app.routes.requests_bp import create_pending_request, mark_delivered, expire_pending_requests
from app.whatsapp_service import (
    send_whatsapp_text,
    normalize_whatsapp_number,
    WHATSAPP_VERIFY_TOKEN,
)

whatsapp_bp = Blueprint("whatsapp_bp", __name__, url_prefix="/whatsapp")

HELP_TEXT = (
    "You can:\n"
    "- Reply *REQUEST* to ask for the next available assistant slot\n"
    "- Reply *STATUS* to check your current request\n"
    "- Reply *DONE* once you've finished your route"
)


@whatsapp_bp.get("/webhook")
def verify_webhook():
    """Meta calls this once when you first configure the webhook URL in the
    App Dashboard, to prove you control this server."""
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == WHATSAPP_VERIFY_TOKEN:
        return challenge or "", 200
    return "Verification failed", 403


@whatsapp_bp.post("/webhook")
def receive_webhook():
    """Every inbound message, delivery receipt, and read receipt comes through
    here. We only care about actual text messages -- everything else is
    acknowledged with 200 and ignored, since Meta retries on non-200."""
    payload = request.get_json(silent=True) or {}

    try:
        entry = payload.get("entry", [])[0]
        change = entry.get("changes", [])[0]
        value = change.get("value", {})
        messages = value.get("messages")
    except (IndexError, AttributeError):
        messages = None

    if not messages:
        # status update (delivered/read) or a payload shape we don't handle -- ignore
        return jsonify({"status": "ignored"}), 200

    for message in messages:
        sender = message.get("from")  # already E.164 digits, no '+'
        msg_type = message.get("type")
        if not sender or msg_type != "text":
            continue
        body = (message.get("text", {}).get("body") or "").strip()
        _handle_message(sender, body)

    return jsonify({"status": "ok"}), 200


def _handle_message(sender, body):
    whatsapp_number = normalize_whatsapp_number(sender)
    assistant = Assistant.find_or_create_by_whatsapp(whatsapp_number)

    if not assistant.name:
        _handle_onboarding(assistant, body)
        return

    command = body.strip().lower()
    if command in ("request", "request a lift", "lift"):
        _handle_request_command(assistant)
    elif command in ("status", "check status"):
        _handle_status_command(assistant)
    elif command in ("done", "finished", "complete", "arrived"):
        _handle_done_command(assistant)
    else:
        send_whatsapp_text(whatsapp_number, f"Hi {assistant.name}! " + HELP_TEXT)


def _handle_onboarding(assistant, body):
    """First-ever message from a new number -> ask for a name.
    Their reply to that -> save it and explain the commands."""
    if body:
        assistant.name = body.strip()[:100]
        db.session.commit()
        send_whatsapp_text(
            assistant.whatsapp,
            f"Thanks, {assistant.name}! You're registered as an Assistant with Agrifora.\n\n" + HELP_TEXT,
        )
    else:
        send_whatsapp_text(
            assistant.whatsapp,
            "Welcome to Agrifora! What's your name?",
        )


def _handle_request_command(assistant):
    ride_request, created = create_pending_request(assistant.id)
    if created:
        send_whatsapp_text(
            assistant.whatsapp,
            "Got it -- you're on the list. We'll message you here as soon as an operator matches you to a route.",
        )
    else:
        send_whatsapp_text(
            assistant.whatsapp,
            f"You already have a pending request (status: {ride_request.status}). "
            "We'll message you here once you're matched.",
        )


def _handle_status_command(assistant):
    expire_pending_requests()
    latest = (
        RideRequest.query.filter_by(assistant_id=assistant.id)
        .order_by(RideRequest.created_at.desc())
        .first()
    )
    if not latest:
        send_whatsapp_text(assistant.whatsapp, "You don't have any requests yet. Reply REQUEST to make one.")
        return

    if latest.status == "pending":
        send_whatsapp_text(assistant.whatsapp, "Your request is still pending -- waiting to be matched.")
    elif latest.status in ("matched", "in_transit"):
        route = latest.route
        destination = route.destination if route else "your route"
        send_whatsapp_text(assistant.whatsapp, f"You're matched to {destination}. Status: {latest.status}.")
    elif latest.status == "delivered":
        send_whatsapp_text(assistant.whatsapp, "Your last request was completed. Reply REQUEST to ask again.")
    elif latest.status == "expired":
        send_whatsapp_text(assistant.whatsapp, "Your request timed out at 6:00am the next day because it was not matched or en route. Reply REQUEST to ask again.")
    elif latest.status == "cancelled":
        send_whatsapp_text(assistant.whatsapp, "That request was cancelled. Reply REQUEST if you need another route.")


def _handle_done_command(assistant):
    """Lets the assistant self-report finishing their route, in case the
    operator hasn't noticed yet or GPS auto-complete didn't fire. Same
    matched/in_transit -> delivered transition as the operator's manual
    button in the app -- whichever side notices first wins."""
    latest = (
        RideRequest.query.filter_by(assistant_id=assistant.id)
        .order_by(RideRequest.created_at.desc())
        .first()
    )
    if not latest or latest.status not in ("matched", "in_transit"):
        send_whatsapp_text(
            assistant.whatsapp,
            "You don't have an active route to mark as finished right now.",
        )
        return

    mark_delivered(latest)
    send_whatsapp_text(
        assistant.whatsapp,
        "Nice work \u2014 marked as finished! Reply REQUEST whenever you're ready for another route.",
    )
