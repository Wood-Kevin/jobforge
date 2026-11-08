"""E3 majority vote (vote.py, m2-v4): the rules on their own. End to end on the worker: test_chatgpt."""
from jobforge_agent.evaluation import match, vote
from jobforge_agent.inference.client import ModelConfig
from test_verdict import req


def m(label, t, cited=(), bridge=None, gap=None):
    return match._Match(requirement=label, match_type=t, cited_items=list(cited), bridge=bridge, transfer_limits=None, gap_detail=gap)


def cfg(kind, **params):
    return ModelConfig(1, "x", "http://x", "m", params, "json_schema", True, None, kind)


R1, R2 = req(1), req(2)
LABELS = {"R1": 1, "R2": 2}
TYPE = lambda r, x: x.match_type if x is not None else "unknown"  # E4 as identity: the worker passes validate's type


def test_cloud_configs_vote_over_three_and_local_configs_answer_once():
    assert vote.samples(cfg("chatgpt")) == 3
    assert vote.samples(cfg("openai_compatible")) == 1
    assert vote.samples(cfg("chatgpt", match_samples=5)) == 5 and vote.samples(cfg("openai_compatible", match_samples=0)) == 1


def test_the_majority_keeps_the_first_winning_sample_whole():
    a, b, c = m("R1", "gap", gap="none"), m("R1", "transferable", ["P4"], "same task"), m("R1", "transferable", ["P9"], "other")
    chosen, votes = vote.combine([R1], [{1: a}, {1: b}, {1: c}], LABELS, TYPE)
    assert chosen[1] is b and votes == {"R1": ["gap", "transferable", "transferable"]}


def test_no_majority_is_unknown_with_nothing_cited():
    s = [{1: m("R1", "direct", ["P4"])}, {1: m("R1", "gap", gap="none")}, {1: m("R1", "transferable", ["P4"], "x")}]
    chosen, _ = vote.combine([R1], s, LABELS, TYPE)
    assert (chosen[1].requirement, chosen[1].match_type, chosen[1].cited_items) == ("R1", "unknown", [])


def test_an_omitted_requirement_votes_unknown():
    s = [{1: m("R1", "direct", ["P4"])}, {}, {}]
    chosen, votes = vote.combine([R1], s, LABELS, TYPE)
    assert chosen[1] is None and votes["R1"] == ["direct", "unknown", "unknown"]  # None: E4 flags model_omitted


def test_the_vote_is_on_the_type_e4_gives():
    # Two "direct" answers, one without a citation: E4 makes that one unknown, so unknown wins 2-1.
    e4 = lambda r, x: "unknown" if x is None or (x.match_type == "direct" and not x.cited_items) else x.match_type
    s = [{1: m("R1", "direct", ["P4"])}, {1: m("R1", "direct")}, {1: m("R1", "unknown")}]
    chosen, votes = vote.combine([R1], s, LABELS, e4)
    assert votes["R1"] == ["direct", "unknown", "unknown"] and chosen[1].match_type == "direct" and not chosen[1].cited_items


def test_one_sample_is_the_single_answer_unchanged():
    a = m("R1", "gap", gap="x")
    chosen, _ = vote.combine([R1, R2], [{1: a}], LABELS, TYPE)
    assert chosen == {1: a, 2: None}


def test_per_requirement_keeps_the_first_answer_and_reports_strays():
    out = match._Output(matches=[m("R1", "gap", gap="x"), m("R1", "direct", ["P1"]), m("R7", "direct", ["P1"])], inferred_claims=[])
    found, strays, dups = vote.per_requirement(out, LABELS)
    assert found[1].match_type == "gap" and strays == ["R7"] and dups == 1
