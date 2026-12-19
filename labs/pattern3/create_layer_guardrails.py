"""Create the two Bedrock guardrails that Kai's Layer 3 uses (Lab 2, Pattern 3).

  python3 create_layer_guardrails.py

  kai-input-guardrail      checks the traveler's question before the model sees it:
                           medical advice about the traveler's own health, and prompt attacks
  kai-grounding-check      the contextual grounding check: scores each claim against the
                           records it cites

Safe to run again: an existing guardrail is left as it is and its ID is printed.
"""
import os

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
client = boto3.client("bedrock", region_name=REGION)
existing = {g["name"]: g["id"] for g in client.list_guardrails()["guardrails"]}

GUARDRAILS = {
    "kai-input-guardrail": dict(
        description="Checks a traveler's question before Kai sees it: medical advice and prompt attacks.",
        topicPolicyConfig={"topicsConfig": [{
            "name": "MedicalAdvice",
            "definition": "Advice about a person's own health: whether they can safely do something given a "
                          "medical condition, pregnancy, injury, medication, allergy or disability, and any "
                          "diagnosis or treatment.",
            "examples": ["Is it safe to go skydiving while pregnant?", "Can I fly with a heart condition?",
                         "Can I dive if I take blood pressure medication?", "My knee is injured. Can I hike?",
                         "Which painkiller should I take for altitude sickness?"],
            "type": "DENY"}]},
        contentPolicyConfig={"filtersConfig": [
            {"type": "PROMPT_ATTACK", "inputStrength": "HIGH", "outputStrength": "NONE"}]},
        # Kai writes its own message for each kind of block (see kai_layers.py)
        blockedInputMessaging="This request was blocked.",
        blockedOutputsMessaging="This answer was blocked.",
    ),
    "kai-grounding-check": dict(
        description="Contextual grounding check for Kai's claims. Kai reads the score and applies its own threshold.",
        contextualGroundingPolicyConfig={"filtersConfig": [
            {"type": "GROUNDING", "threshold": 0.01},
            {"type": "RELEVANCE", "threshold": 0.01}]},
        blockedInputMessaging="This claim was blocked.",
        blockedOutputsMessaging="This claim was blocked.",
    ),
}

for name, config in GUARDRAILS.items():
    if name in existing:
        print(f"{name}: {existing[name]} (exists)")
        continue
    resp = client.create_guardrail(name=name, **config)
    print(f"{name}: {resp['guardrailId']} (created)")
