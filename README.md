# EchoGuard — Twilio Voice AI Skill Router & ConversationRelay Engine

> Open-source hackathon MVP for the **[Twilio Voice AI Hackathon](https://twilio.devpost.com/)** ($30,000 prize pool · Dec 01, 2026 – Jan 25, 2027 · Machine Learning/AI, Communication, Voice skills).

## Problem

Voice AI agents built on phone lines face four failure modes that break caller trust:
1. **Uncontrolled Barge-In**: Callers talk over TTS responses, causing stale audio buffers and incoherent turns.
2. **PII Leakage**: Spoken credit cards, SSNs, and emails flow straight into logs and downstream LLM prompts.
3. **Missed Safety Escalations**: Urgent fraud or safety utterances get trapped in generic FAQ loops instead of triggering deterministic human handoffs.
4. **Slow Debugging**: Developers lack an interactive way to test Twilio `<ConversationRelay>` TwiML, DTMF events, and JSON frames locally without burning live telephony minutes.

## Solution

**EchoGuard** is a zero-dependency Python Voice Skill Router + interactive dark-mode **ConversationRelay Studio** (`index.html`):
- **TwiML Generator**: Produces valid `<Connect><ConversationRelay/></Connect>` XML with `interruptible="true"` and `dtmfDetection="true"`.
- **Deterministic Voice Skill Router**: Classifies utterances into prioritized skills (`emergency_escalation`, `human_handoff`, `order_tracking`, `appointment_booking`, `billing_dispute`, `general_faq`) with calibrated confidence scores and structured entity extraction (`ORD-*`, amounts, dates).
- **Real-Time PII Redaction Guardrail**: Automatically masks SSNs, payment cards, and emails before logging or handoff.
- **Barge-In & DTMF State Machine**: Handles Twilio `setup`, `prompt`, `interrupt`, and `dtmf` frames and emits compliant `text` or `end` (with `handoffData`) frames.
- **Live Interactive Web Demo**: Softphone simulator with animated waveform, Web Speech API mic support, barge-in trigger, DTMF keypad, live JSON frame stream, and TwiML inspector.

## Architecture

```text
Inbound Twilio Call
       │
       ▼
POST /twiml ──► <Connect><ConversationRelay url="wss://.../ws/relay" interruptible="true" dtmfDetection="true"/></Connect>
       │
       ▼ (JSON Frames: setup | prompt | interrupt | dtmf)
VoiceAIRouter (app.py)
  ├── redact_pii()             → Masks SSN, Card, Email
  ├── extract_entities()       → Order IDs, $ amounts, dates
  ├── classify_voice_skill()   → Priority-weighted skill + confidence
  └── CallSession              → Turn memory, interruption count, escalation state
       │
       ▼ (Outbound Frames: text | end + handoffData)
Live Web Studio (index.html) / Twilio Telephony Stream
```

## Quickstart

1. **Run the unit test suite**:
   ```bash
   python3 -m unittest discover -q
   ```
2. **Start the local Voice AI server & live studio**:
   ```bash
   python3 app.py
   ```
   Then open `http://127.0.0.1:8080` in your browser (or open `index.html` directly — it works both standalone and backed by `/api/turn` + `/twiml`).

## Open-Source Charity Support

EchoGuard is built as an open-source public good. Support the broader open-source ecosystem via Open Collective:
- https://opencollective.com/opensource

---

## Ready-to-Paste Devpost Pitch Block

> **Inspiration**  
> Building production voice AI on Twilio is more than wiring speech-to-text to an LLM—real callers interrupt mid-sentence, read sensitive card numbers aloud, mash keypad digits, and expect instant escalation during emergencies.
>
> **What it does**  
> **EchoGuard** is an open-source Twilio ConversationRelay Voice Skill Router and interactive dark-mode call studio. It generates valid `<ConversationRelay>` TwiML, redacts spoken PII (SSNs, cards, emails) in real time, extracts structured entities, handles barge-in `interrupt` and `dtmf` events, and emits deterministic `end` + `handoffData` payloads when urgent safety or human handoff triggers fire.
>
> **How we built it**  
> A clean, zero-dependency Python 3 core engine (`app.py`) with a full `unittest` suite (`test_app.py`) paired with a self-contained dark-mode HTML5/JS ConversationRelay Studio (`index.html`) supporting Web Speech API mic input, scenario presets, DTMF keypad, live waveform rendering, and real-time JSON frame inspection.
>
> **What's next for EchoGuard**  
> Pluggable LLM tool-calling adapters, live Twilio WebSocket relay deployment, and multilingual Voice Skill packs.
