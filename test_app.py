"""Unit tests for EchoGuard Twilio Voice AI Skill Router & ConversationRelay Engine."""

import json
import unittest
import xml.etree.ElementTree as ET

from app import (
    VoiceAIRouter,
    build_conversation_relay_twiml,
    classify_voice_skill,
    extract_entities,
    redact_pii,
)


class TestEchoGuardVoiceAI(unittest.TestCase):
    def test_twiml_generation_is_valid_xml(self) -> None:
        xml_str = build_conversation_relay_twiml(
            websocket_url="wss://voice.example.com/relay?env=prod&v=1",
            welcome_greeting='Welcome to "EchoGuard" & Support',
        )
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "Response")
        relay = root.find("./Connect/ConversationRelay")
        self.assertIsNotNone(relay)
        assert relay is not None
        self.assertEqual(
            relay.attrib["url"], "wss://voice.example.com/relay?env=prod&v=1"
        )
        self.assertEqual(relay.attrib["dtmfDetection"], "true")
        self.assertEqual(relay.attrib["interruptible"], "true")

    def test_pii_redaction_masks_ssn_card_and_email(self) -> None:
        raw = "My email is alice@example.com, SSN 123-45-6789, card 4111-2222-3333-4444."
        sanitized, types = redact_pii(raw)
        self.assertIn("[REDACTED_EMAIL]", sanitized)
        self.assertIn("[REDACTED_SSN]", sanitized)
        self.assertIn("[REDACTED_CARD]", sanitized)
        self.assertNotIn("alice@example.com", sanitized)
        self.assertNotIn("123-45-6789", sanitized)
        self.assertCountEqual(types, ["ssn", "card", "email"])

    def test_entity_extraction_and_order_tracking_routing(self) -> None:
        utterance = "Where is my order ORD-90210 scheduled for tomorrow?"
        entities = extract_entities(utterance)
        self.assertEqual(entities["order_id"], "ORD-90210")
        self.assertEqual(entities["date"], "Tomorrow")

        routed = classify_voice_skill(utterance)
        self.assertEqual(routed["skill"], "order_tracking")
        self.assertFalse(routed["handoff"])
        self.assertIn("ORD-90210", routed["response"])
        self.assertGreaterEqual(routed["confidence"], 0.7)

    def test_emergency_escalation_overrides_lower_priority_intents(self) -> None:
        routed = classify_voice_skill(
            "I see an unauthorized charge on my bill and my card was stolen!"
        )
        self.assertEqual(routed["skill"], "emergency_escalation")
        self.assertTrue(routed["handoff"])

    def test_conversation_relay_lifecycle_with_barge_in_and_dtmf(self) -> None:
        router = VoiceAIRouter()
        call_sid = "CA1234567890"

        setup_res = router.handle_frame(
            {"type": "setup", "callSid": call_sid, "from": "+14155550199"}
        )
        self.assertEqual(setup_res["outbound"]["type"], "text")
        self.assertEqual(setup_res["telemetry"]["session"]["callSid"], call_sid)

        prompt_res = router.handle_frame(
            {
                "type": "prompt",
                "callSid": call_sid,
                "voicePrompt": "I was overcharged $49.99, email me at bob@test.io",
            }
        )
        self.assertEqual(prompt_res["telemetry"]["skill"], "billing_dispute")
        self.assertEqual(prompt_res["telemetry"]["piiDetected"], ["email"])
        self.assertIn("$49.99", prompt_res["outbound"]["token"])
        self.assertEqual(prompt_res["telemetry"]["session"]["piiRedactions"], 1)

        interrupt_res = router.handle_frame(
            {
                "type": "interrupt",
                "callSid": call_sid,
                "utteranceUntilInterrupt": "I see your billing inquiry",
            }
        )
        self.assertEqual(interrupt_res["telemetry"]["event"], "interrupt")
        self.assertEqual(interrupt_res["telemetry"]["session"]["interruptions"], 1)

        dtmf_res = router.handle_frame(
            {"type": "dtmf", "callSid": call_sid, "digit": "0"}
        )
        self.assertEqual(dtmf_res["outbound"]["type"], "end")
        handoff_payload = json.loads(dtmf_res["outbound"]["handoffData"])
        self.assertEqual(handoff_payload["reason"], "human_handoff")
        self.assertTrue(dtmf_res["telemetry"]["session"]["escalated"])


if __name__ == "__main__":
    unittest.main()
