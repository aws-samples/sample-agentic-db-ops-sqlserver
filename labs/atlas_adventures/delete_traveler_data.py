"""Delete everything Atlas keeps about one traveler's chats: their Kai conversations in
AgentCore Memory, their rows in TravelHub dbo.AgentAnswerAudit and their stored answers.

  python3 delete_traveler_data.py bob

The same as "Delete my data" in the chat, for an operator handling a deletion request.
The traveler's sign-in itself (Amazon Cognito) is kept.
"""
import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
import kai_client  # noqa: E402

if len(sys.argv) != 2:
    sys.exit(__doc__)
pool = os.getenv("ATLAS_USER_POOL_ID", "")
if not pool:
    sys.exit("ATLAS_USER_POOL_ID is not set: the Code Editor stack creates the Atlas traveler pool.")
idp = boto3.client("cognito-idp", region_name=os.getenv("AWS_REGION", "us-west-2"))
try:
    user = idp.admin_get_user(UserPoolId=pool, Username=sys.argv[1])
except idp.exceptions.UserNotFoundException:
    sys.exit(f"No traveler named {sys.argv[1]}")
sub = next(a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub")
done = kai_client.delete_traveler_data(sub)
print(f"Traveler {sys.argv[1]} ({sub}): deleted {done['memory_sessions']} conversations "
      f"({done['memory_events']} memory events), {done['audit_rows']} audit rows, {done['jobs']} stored answers")
