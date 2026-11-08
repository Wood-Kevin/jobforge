"""E3 majority vote: the matching request is asked `samples(cfg)` times and each requirement keeps the
answer most samples agree on (2026-11-08, ARCHITECTURE 6.4).

Why: the ChatGPT config takes no temperature, and the same request answered five times gave a
different verdict on 10 of 16 jobs (61 of 213 requirements changed type), mostly a requirement
answered on one run and "unknown" on the next. High reasoning effort made it worse (117 of 213).
A vote leaves the prompt and the E4-E6 rules as they are and removes the run-to-run noise.

The vote is on each sample's type after E4 (validate.model_match), not on what the model said:
a "direct" without a citation counts as the "unknown" it becomes. The match kept is the first
sample whose type won, so its citations, bridge and gap detail are one coherent answer. With no
majority (three different types) the requirement is "unknown": the samples could not tell, which
is what "unknown" means in the prompt. One sample (local configs at temperature 0) is exactly the
single-answer behavior before the vote.

Alternative not taken: a prompt that asks the model to be more decisive. It changes what is
judged, not how steadily, and more reasoning alone made the answers less steady.
"""
from __future__ import annotations

import collections
from typing import Callable

from jobforge_agent.evaluation import match, validate
from jobforge_agent.evaluation.facts import Req
from jobforge_agent.inference.client import ModelConfig

CLOUD_SAMPLES = 3  # configs without temperature control (chatgpt); a config's params.match_samples overrides


def samples(cfg: ModelConfig) -> int:
    n = int(cfg.params.get("match_samples", CLOUD_SAMPLES if cfg.provider_kind == "chatgpt" else 1))
    return max(1, n)


def e4_judge(snap, rules, now: int) -> Callable[[Req, object], str]:
    """The type E4 gives one sample's answer. Citations outside the snapshot are dropped first, as the
    FK on match_citations drops them when the kept answer is stored (store.store_model_match)."""
    def judge(r: Req, m) -> str:
        bad = frozenset(i for i in (match.item_id(x) for x in m.cited_items) if i not in snap.items) if m else frozenset()
        return validate.model_match(r, m, snap, snap.completeness, rules, now, bad).match_type
    return judge


def per_requirement(out, labels: dict[str, int]) -> tuple[dict[int, object], list[str], int]:
    """One sample's matches by requirement id: first answer per requirement stands; labels the
    prompt never had are returned for the raw record."""
    found: dict[int, object] = {}
    unknown_labels, duplicates = [], 0
    for m in out.matches:
        rid = labels.get(m.requirement)
        if rid is None:
            unknown_labels.append(m.requirement)
        elif rid in found:
            duplicates += 1
        else:
            found[rid] = m
    return found, unknown_labels, duplicates


def combine(reqs: list[Req], sample_matches: list[dict[int, object]], labels: dict[str, int],
            judge: Callable[[Req, object], str]) -> tuple[dict[int, object], dict[str, list[str]]]:
    """The match kept per requirement (None: omitted by every sample that won) and each label's votes."""
    label_of = {rid: label for label, rid in labels.items()}
    chosen: dict[int, object] = {}
    votes: dict[str, list[str]] = {}
    for r in reqs:
        answers = [s.get(r.id) for s in sample_matches]
        types = [judge(r, m) for m in answers]
        votes[label_of[r.id]] = types
        top, n = collections.Counter(types).most_common(1)[0]
        if n * 2 > len(types):
            chosen[r.id] = answers[types.index(top)]
        else:
            chosen[r.id] = match.unknown(label_of[r.id])
    return chosen, votes
