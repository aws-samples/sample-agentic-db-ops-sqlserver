"""Who a stay suits, from its amenities. One rule, used by build_graph.py (the travel graph)
and by Kai's search_stays tool, so the graph and the tool always agree."""
import json

FAMILY_AMENITIES = {"kids_club", "family_suites", "family_rooms"}


def amenity_set(amenities_json):
    """The amenities a stay has: the keys whose value is true or 1."""
    return {k for k, v in json.loads(amenities_json or "{}").items() if v in (True, 1)}


def stay_fit(amenities):
    """(suitable_for, not_suitable_for) as sets of "Family" / "Couple"."""
    suitable, not_suitable = set(), set()
    if amenities & FAMILY_AMENITIES:
        suitable.add("Family")
    if "adults_only" in amenities:
        not_suitable.add("Family")
        suitable.add("Couple")
    return suitable, not_suitable
