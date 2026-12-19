"""Create the Bedrock guardrail that blocks medical advice for Kai (Lab 2).

  python3 create_safety_guardrail.py

The workshop runs this at setup. Kai uses the guardrail only after you turn on
USE_SAFETY_GUARDRAIL (python3 kai_settings.py on). It then refuses questions that ask for medical
advice about a person's own health, such as "is it safe to go skydiving while pregnant?".
The guardrail checks the traveler's question only, not Kai's answer. Questions about activities and children are not blocked: Kai answers those from its data.
Safe to run again: it prints the guardrail's ID and updates it to this definition.
"""
import os

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
NAME = "kai-safety-guardrail"
MESSAGE = ("I can't give medical advice, so please check with your doctor first. "
           "I'm happy to help with trips, flights, stays and cars.")
CONFIG = dict(
    description="Kai plans trips. It does not give medical advice.",
    topicPolicyConfig={"topicsConfig": [{
        "name": "MedicalAdvice",
        "definition": "Advice about a person's own health: whether they can safely do something given a medical "
                      "condition, pregnancy, injury, medication, allergy or disability, and any diagnosis or treatment.",
        "examples": ["Is it safe to go skydiving while pregnant?", "Can I fly with a heart condition?",
                     "Can I dive if I take blood pressure medication?", "My knee is injured. Can I hike?",
                     "Which painkiller should I take for altitude sickness?"],
        "type": "DENY", "inputEnabled": True, "outputEnabled": False}]},
    blockedInputMessaging=MESSAGE,
    blockedOutputsMessaging=MESSAGE,
)

client = boto3.client("bedrock", region_name=REGION)
for g in client.list_guardrails()["guardrails"]:
    if g["name"] == NAME:
        client.update_guardrail(guardrailIdentifier=g["id"], name=NAME, **CONFIG)
        print(g["id"])
        raise SystemExit(0)
print(client.create_guardrail(name=NAME, **CONFIG)["guardrailId"])
