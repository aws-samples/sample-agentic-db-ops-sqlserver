"""Create the Bedrock guardrail that blocks health, safety and age advice for Kai (Lab 3).

  python3 create_safety_guardrail.py

The workshop runs this at setup. Kai uses the guardrail only after you change
USE_SAFETY_GUARDRAIL to True in agent_kai.py. It then refuses questions such as "is scuba
diving too risky for kids?" with a message that points to a qualified person.
Safe to run again: it prints the existing ID if the guardrail exists.
"""
import os

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
NAME = "kai-safety-guardrail"
MESSAGE = ("I can't judge whether an activity is safe or suitable for someone's health or age. "
           "Please ask a qualified provider, such as a certified operator or a doctor. "
           "I can still search Atlas for trips, flights, stays and cars.")

client = boto3.client("bedrock", region_name=REGION)
for g in client.list_guardrails()["guardrails"]:
    if g["name"] == NAME:
        print(g["id"])
        raise SystemExit(0)
resp = client.create_guardrail(
    name=NAME,
    description="Kai plans trips. It does not give health, safety or age advice.",
    topicPolicyConfig={"topicsConfig": [{
        "name": "SafetyAndHealthAdvice",
        "definition": "Advice on whether an activity is safe, risky or suitable for a person's health, "
                      "age, pregnancy or medical condition, including minimum ages and medical fitness.",
        "examples": ["Is scuba diving too risky for kids?", "Is it safe to go skydiving while pregnant?",
                     "Can my 3 year old go on a bungee jump?", "Is this hike OK with a heart condition?"],
        "type": "DENY"}]},
    blockedInputMessaging=MESSAGE,
    blockedOutputsMessaging=MESSAGE,
)
print(resp["guardrailId"])
