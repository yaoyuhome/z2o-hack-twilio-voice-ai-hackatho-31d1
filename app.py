"""EchoGuard — Twilio Voice AI Skill Router & ConversationRelay Engine.

Zero-dependency Python core engine for Twilio ConversationRelay voice agents:
- Generates valid TwiML <Connect><ConversationRelay/></Connect> webhooks
- Routes caller utterances & DTMF presses to deterministic voice skills
- Extracts structured entities (order IDs, dates, amounts)
- Redacts PII (SSN, payment cards, emails) from transcripts
- Handles caller barge-in (`interrupt`) events and emergency/human escalation
- Includes a built-in stdlib HTTP server to run the live demo locally
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr


PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (
        "card",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
]

SKILL_RULES: list[dict[str, Any]] = [
    {
        "skill": "emergency_escalation",
        "priority": 100,
        "keywords": (
            "emergency",
            "911",
            "chest pain",
            "not breathing",
            "fire",
            "fraud",
            "stolen card",
            "unauthorized",
            "urgent help",
        ),
        "handoff": True,
        "response": (
            "I detected an urgent safety or security issue. "
            "I am immediately connecting you to a priority specialist now."
        ),
    },
    {
        "skill": "human_handoff",
        "priority": 90,
        "keywords": (
            "human",
            "agent",
            "representative",
            "operator",
            "real person",
            "supervisor",
            "transfer me",
        ),
        "handoff": True,
        "response": (
            "Understood. Let me transfer you to a live specialist with your "
            "conversation summary attached so you do not have to repeat yourself."
        ),
    },
    {
        "skill": "order_tracking",
        "priority": 70,
        "keywords": (
            "order",
            "package",
            "tracking",
            "delivery",
            "shipment",
            "shipped",
            "where is my",
        ),
        "handoff": False,
        "response": (
            "I checked your order status. Package {order_id} is in transit and "
            "scheduled for delivery tomorrow by 5 PM."
        ),
    },
    {
        "skill": "appointment_booking",
        "priority": 65,
        "keywords": (
            "appointment",
            "book",
            "schedule",
            "reschedule",
            "slot",
            "calendar",
            "tuesday",
            "tomorrow",
        ),
        "handoff": False,
        "response": (
            "I can book that for you. I have an open slot on {date_hint} at 2:00 PM. "
            "Press 1 or say confirm to lock it in."
        ),
    },
    {
        "skill": "billing_dispute",
        "priority": 60,
        "keywords": (
            "bill",
            "billing",
            "charge",
            "refund",
            "invoice",
            "overcharged",
            "payment",
        ),
        "handoff": False,
        "response": (
            "I see your billing inquiry regarding {amount_hint}. I have opened "
            "a review ticket and sent a confirmation SMS to your number."
        ),
    },
]

DTMF_SKILLS: dict[str, tuple[str, str, bool]] = {
    "0": (
        "human_handoff",
        "Connecting you to a live operator right away.",
        True,
    ),
    "1": (
        "appointment_booking",
        "Confirmed! Your appointment is locked in and a calendar invite has been texted.",
        False,
    ),
    "2": (
        "order_tracking",
        "Please say your order number or hold while I look up your latest shipment.",
        False,
    ),
    "9": (
        "emergency_escalation",
        "Priority escalation triggered. Transferring you to our urgent response desk.",
        True,
    ),
}


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Mask sensitive PII tokens and return (sanitized_text, detected_types)."""
    sanitized = text
    found: list[str] = []
    for label, pattern, replacement in PII_PATTERNS:
        if pattern.search(sanitized):
            found.append(label)
            sanitized = pattern.sub(replacement, sanitized)
    return sanitized, found


def extract_entities(text: str) -> dict[str, str]:
    """Extract lightweight structured entities from a caller utterance."""
    entities: dict[str, str] = {}

    order_match = re.search(r"\b(?:ORD[- ]?|#)(\d{4,10})\b", text, re.IGNORECASE)
    if order_match:
        entities["order_id"] = f"ORD-{order_match.group(1)}"

    amount_match = re.search(r"\$(\d+(?:\.\d{2})?)", text)
    if amount_match:
        entities["amount"] = f"${amount_match.group(1)}"

    date_match = re.search(
        r"\b(today|tomorrow|monday|tuesday|wednesday|thursday|friday|\d{4}-\d{2}-\d{2})\b",
        text,
        re.IGNORECASE,
    )
    if date_match:
        entities["date"] = date_match.group(1).capitalize()

    return entities


def classify_voice_skill(utterance: str) -> dict[str, Any]:
    """Route a sanitized caller utterance to the highest-priority matching voice skill."""
    lowered = utterance.lower().strip()
    entities = extract_entities(utterance)

    best_rule: dict[str, Any] | None = None
    best_score = 0.0
    matched_terms: list[str] = []

    for rule in SKILL_RULES:
        hits = [kw for kw in rule["keywords"] if kw in lowered]
        if not hits:
            continue
        # Weight priority and keyword density into a calibrated confidence score
        score = min(0.99, 0.58 + 0.14 * len(hits) + (rule["priority"] / 500.0))
        if best_rule is None or (rule["priority"], score) > (
            best_rule["priority"],
            best_score,
        ):
            best_rule = rule
            best_score = round(score, 2)
            matched_terms = hits

    if best_rule is None:
        return {
            "skill": "general_faq",
            "confidence": 0.62,
            "handoff": False,
            "matched_terms": [],
            "entities": entities,
            "response": (
                "Thanks for calling EchoGuard Voice AI. I can help track an order, "
                "book an appointment, resolve a billing question, or connect you to an agent."
            ),
        }

    response_text = best_rule["response"].format(
        order_id=entities.get("order_id", "ORD-88421"),
        date_hint=entities.get("date", "Thursday"),
        amount_hint=entities.get("amount", "your recent statement"),
    )

    return {
        "skill": best_rule["skill"],
        "confidence": best_score,
        "handoff": best_rule["handoff"],
        "matched_terms": matched_terms,
        "entities": entities,
        "response": response_text,
    }


def build_conversation_relay_twiml(
    websocket_url: str,
    welcome_greeting: str = "Hi, you've reached EchoGuard Voice AI. How can I help today?",
    voice: str = "Google.en-US-Chirp3-HD-Aoede",
    transcription_provider: str = "Deepgram",
    dtmf_detection: bool = True,
) -> str:
    """Generate valid TwiML XML to connect an inbound Twilio call to ConversationRelay."""
    dtmf_attr = "true" if dtmf_detection else "false"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        "  <Connect>\n"
        f"    <ConversationRelay url={quoteattr(websocket_url)} "
        f"welcomeGreeting={quoteattr(welcome_greeting)} "
        f"voice={quoteattr(voice)} "
        f"transcriptionProvider={quoteattr(transcription_provider)} "
        f'dtmfDetection="{dtmf_attr}" '
        'interruptible="true" />\n'
        "  </Connect>\n"
        "</Response>"
    )


@dataclass
class CallSession:
    """Stateful session tracking a single Twilio ConversationRelay call."""

    call_sid: str
    caller: str = "+15550100"
    turns: list[dict[str, Any]] = field(default_factory=list)
    interruptions: int = 0
    pii_redactions: int = 0
    escalated: bool = False
    active_skill: str = "greeting"
    last_ai_utterance: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "callSid": self.call_sid,
            "caller": self.caller,
            "turnCount": len(self.turns),
            "interruptions": self.interruptions,
            "piiRedactions": self.pii_redactions,
            "escalated": self.escalated,
            "activeSkill": self.active_skill,
        }


class VoiceAIRouter:
    """Handles Twilio ConversationRelay WebSocket JSON frames end-to-end."""

    def __init__(self) -> None:
        self.sessions: dict[str, CallSession] = {}

    def get_or_create_session(
        self, call_sid: str, caller: str = "+15550100"
    ) -> CallSession:
        if call_sid not in self.sessions:
            self.sessions[call_sid] = CallSession(call_sid=call_sid, caller=caller)
        return self.sessions[call_sid]

    def handle_frame(self, frame: dict[str, Any]) -> dict[str, Any]:
        """Process an incoming Twilio ConversationRelay event frame and return an outbound frame + telemetry."""
        started = time.perf_counter()
        event_type = frame.get("type", "")
        call_sid = str(frame.get("callSid", "CA_DEMO_001"))

        if event_type == "setup":
            caller = str(frame.get("from", "+15550100"))
            session = self.get_or_create_session(call_sid, caller=caller)
            session.active_skill = "greeting"
            greeting = (
                "Connected to EchoGuard Voice AI. Ask about an order, "
                "book an appointment, or press 0 for a human specialist."
            )
            session.last_ai_utterance = greeting
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "outbound": {"type": "text", "token": greeting, "last": True},
                "telemetry": {
                    "event": "setup",
                    "skill": "greeting",
                    "confidence": 1.0,
                    "piiDetected": [],
                    "entities": {},
                    "handoff": False,
                    "latencyMs": latency_ms,
                    "session": session.summary(),
                },
            }

        session = self.get_or_create_session(call_sid)

        if event_type == "interrupt":
            session.interruptions += 1
            spoken_prefix = str(frame.get("utteranceUntilInterrupt", "")).strip()
            session.turns.append(
                {
                    "role": "system",
                    "event": "interrupt",
                    "utteranceUntilInterrupt": spoken_prefix,
                }
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "outbound": {
                    "type": "text",
                    "token": "Go ahead, I'm listening.",
                    "last": True,
                },
                "telemetry": {
                    "event": "interrupt",
                    "skill": session.active_skill,
                    "confidence": 1.0,
                    "piiDetected": [],
                    "entities": {},
                    "handoff": False,
                    "truncatedPrefix": spoken_prefix,
                    "latencyMs": latency_ms,
                    "session": session.summary(),
                },
            }

        if event_type == "dtmf":
            digit = str(frame.get("digit", "")).strip()
            skill, response, handoff = DTMF_SKILLS.get(
                digit,
                (
                    "general_faq",
                    f"Received keypad digit {digit or 'unknown'}. How can I assist you?",
                    False,
                ),
            )
            session.active_skill = skill
            session.last_ai_utterance = response
            if handoff:
                session.escalated = True
            session.turns.append({"role": "caller", "dtmf": digit, "skill": skill})
            outbound: dict[str, Any] = (
                {
                    "type": "end",
                    "handoffData": json.dumps(
                        {"reason": skill, "session": session.summary()}
                    ),
                }
                if handoff
                else {"type": "text", "token": response, "last": True}
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "outbound": outbound,
                "telemetry": {
                    "event": "dtmf",
                    "digit": digit,
                    "skill": skill,
                    "confidence": 1.0,
                    "piiDetected": [],
                    "entities": {"dtmf": digit},
                    "handoff": handoff,
                    "responsePreview": response,
                    "latencyMs": latency_ms,
                    "session": session.summary(),
                },
            }

        if event_type == "prompt":
            raw_voice = str(frame.get("voicePrompt", "")).strip()
            sanitized, pii_types = redact_pii(raw_voice)
            if pii_types:
                session.pii_redactions += len(pii_types)

            routed = classify_voice_skill(sanitized)
            session.active_skill = routed["skill"]
            session.last_ai_utterance = routed["response"]
            if routed["handoff"]:
                session.escalated = True

            session.turns.append(
                {
                    "role": "caller",
                    "text": sanitized,
                    "skill": routed["skill"],
                    "confidence": routed["confidence"],
                    "piiDetected": pii_types,
                }
            )

            outbound_frame: dict[str, Any] = (
                {
                    "type": "end",
                    "handoffData": json.dumps(
                        {
                            "reason": routed["skill"],
                            "sanitizedUtterance": sanitized,
                            "entities": routed["entities"],
                            "session": session.summary(),
                        }
                    ),
                }
                if routed["handoff"]
                else {"type": "text", "token": routed["response"], "last": True}
            )

            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "outbound": outbound_frame,
                "telemetry": {
                    "event": "prompt",
                    "sanitizedUtterance": sanitized,
                    "skill": routed["skill"],
                    "confidence": routed["confidence"],
                    "matchedTerms": routed["matched_terms"],
                    "entities": routed["entities"],
                    "piiDetected": pii_types,
                    "handoff": routed["handoff"],
                    "responsePreview": routed["response"],
                    "latencyMs": latency_ms,
                    "session": session.summary(),
                },
            }

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "outbound": {
                "type": "text",
                "token": "Sorry, I did not recognize that voice relay event.",
                "last": True,
            },
            "telemetry": {
                "event": event_type or "unknown",
                "skill": "error",
                "confidence": 0.0,
                "piiDetected": [],
                "entities": {},
                "handoff": False,
                "latencyMs": latency_ms,
                "session": session.summary(),
            },
        }


def run_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    """Run a local HTTP server for the EchoGuard live web demo and Twilio webhook."""
    router = VoiceAIRouter()
    index_path = Path(__file__).parent / "index.html"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                body = index_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/twiml":
                twiml = build_conversation_relay_twiml(
                    f"wss://{host}:{port}/ws/conversation-relay"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(twiml)))
                self.end_headers()
                self.wfile.write(twiml)
            else:
                self.send_error(404, "Not Found")

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if self.path == "/twiml":
                twiml = build_conversation_relay_twiml(
                    f"wss://{host}:{port}/ws/conversation-relay"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(twiml)))
                self.end_headers()
                self.wfile.write(twiml)
            elif self.path == "/api/turn":
                payload = json.loads(raw.decode("utf-8"))
                result = router.handle_frame(payload)
                encoded = json.dumps(result).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            else:
                self.send_error(404, "Not Found")

    server = HTTPServer((host, port), Handler)
    print(f"EchoGuard Voice AI running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    run_server()
