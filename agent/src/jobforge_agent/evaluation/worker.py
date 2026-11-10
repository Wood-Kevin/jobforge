"""The evaluation step of the model worker: E3 (model) -> E4 -> E5/E6 (ARCHITECTURE 3.4, 6.4).

It runs in the same loop as the analysis worker and shares its health gate, so there is one
model call at a time and one place that knows whether the server is up. Each loop iteration:
1. sync() — code only, so it runs while inference is down: snapshot, queue, recompute
   ("recommendations still recompute", 6.8);
2. if the gate says up, claim the oldest pending evaluation and process it. Evaluations go
   before analyses so a job that is half way through the pipeline reaches a recommendation first.

Attempt accounting matches analysis (worker.py there): unavailable -> back to pending, no attempt;
timeout / HTTP error -> one attempt, failed after 3; context overflow -> failed; an unusable answer
(schema-invalid, cut at the output limit, or naming requirements the request never had) gets one retry,
then failed invalid_output / budget_exhausted, and the next sync asks once more (store._RETRY_ONCE); a bug in E4-E6 or
persist -> failed internal_error, the loop goes on.
A cloud config asks the same request vote.samples() times, one after another, and each requirement
keeps the majority answer (vote.py); each sample has its own schema retry, and a sample that fails
fails the evaluation as one answer would (samples already received are kept only in raw_response).
Requirements matched by code (eligibility) never reach the model; with nothing for the model
to match (no fit requirements or an empty profile) no call is made at all.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from typing import Awaitable, Callable

from jobforge_agent import logs
from jobforge_agent.analysis.worker import HealthGate
from jobforge_agent.evaluation import facts, match, store, validate, vote
from jobforge_agent.evaluation.assess import load_rules
from jobforge_agent.evaluation.versions import VERDICT_RULE_VERSION
from jobforge_agent.inference.client import InferenceClient, InferenceError, ModelConfig, load_config


def _now_ms() -> int:
    return int(time.time() * 1000)


class EvaluationWorker:
    def __init__(self, conn: sqlite3.Connection, client: InferenceClient, gate: HealthGate,
                 on_events: Callable[[], None] = lambda: None, now_ms: Callable[[], int] = _now_ms,
                 before_call: Callable[[], Awaitable[None]] | None = None):
        assert getattr(conn, "component", None) == "evaluation", "the worker writes through the evaluation connection"
        self.conn = conn
        self.client = client
        self.gate = gate
        self.on_events = on_events
        self.now_ms = now_ms
        self.before_call = before_call  # test hook: runs just before each model call
        self.log = logs.get("evaluation")
        self.calls = 0
        self._waiting_logged: int | None = None

    def status(self) -> dict:
        ready, waiting = store.pending_config_ids(self.conn)
        return {"counts": store.counts(self.conn), "pending_waiting_for_disabled_config": waiting, "configs_with_work": ready,
                "inference": self.gate.snapshot()}

    def sync(self) -> store.SyncResult:
        r = store.sync(self.conn, self.now_ms())
        if r.snapshot_created:
            self.log.info("profile_snapshot_created", snapshot_id=r.snapshot_id)
        if r.queued:
            self.log.info("evaluations_queued", count=r.queued, superseded=r.superseded, snapshot_id=r.snapshot_id)
        if r.recomputed:
            self.log.info("recommendations_recomputed", count=r.recomputed, rule_version=VERDICT_RULE_VERSION)
        if r.queued or r.recomputed:
            self.on_events()
        return r

    async def run_once(self) -> str | None:
        # First, so sync() queues on the matching step's config as it is now (own or fallback, SPEC D18).
        await self.gate.recheck_due(self.conn)
        try:
            self.sync()
        except Exception as exc:  # visible in the error log; claiming below and posting analysis go on
            self.log.error("evaluation_sync_failed", error=f"{type(exc).__name__}: {exc}")
        ready, waiting = store.pending_config_ids(self.conn)
        if waiting != self._waiting_logged and waiting:
            self.log.warning("evaluation_waiting", pending=waiting, reason="model_config_not_enabled")
        self._waiting_logged = waiting
        # A stored answer to the exact same request needs no model, so no health gate either.
        c = store.claim_reusable(self.conn, self.now_ms(), lease_ms=300_000)
        if c is not None:
            cfg = load_config(self.conn, c.model_config_id)
            return await self.process(c, cfg)
        for config_id in ready:
            cfg = load_config(self.conn, config_id)
            if cfg is None or not await self.gate.available(cfg):
                continue
            # Up to two attempts per sample (vote.samples), each up to the config's timeout.
            c = store.claim(self.conn, cfg.id, self.now_ms(), lease_ms=int(cfg.timeout_s * 2 * vote.samples(cfg) * 1000) + 60_000)
            if c is None:
                continue
            return await self.process(c, cfg)
        return None

    async def process(self, c: store.Claim, cfg: ModelConfig) -> str | None:
        t0 = time.perf_counter()
        attempts: list[dict] = []
        try:
            prep = store.prepare(self.conn, c.analysis_id, c.snapshot_id, c.title, cfg)
            reqs, snap, by_code, by_model = prep.reqs, prep.snap, prep.by_code, prep.by_model
            rules = load_rules(VERDICT_RULE_VERSION)
            facts_list = snap.facts()
            fact_matches = [validate.fact_match(r, facts.check(r, facts_list, snap.completeness, reqs), rules) for r in by_code]
            experience = snap.experience()
            model_matches: dict[int, object] = {}
            skipped: dict[int, str] = {}
            claims: list = []
            raw: dict = {"attempts": attempts}
            if by_model and not experience:
                skipped = {r.id: "no_profile_items_model_not_called" for r in by_model}
            elif by_model:
                msgs, labels, fmt = prep.msgs, prep.labels, prep.fmt
                n = vote.samples(cfg)
                outs: list = []
                stored = store.stored_answer(self.conn, prep.sha, cfg.id) if prep.sha else None
                if stored is not None:
                    try:
                        if len(stored["contents"]) != n:  # the hash includes the count, so only if that rule moved
                            raise match.InvalidOutput(f"{len(stored['contents'])} stored samples, {n} needed")
                        outs = [match.parse(x) for x in stored["contents"]]
                        raw.update(reused_from=stored["from_evaluation_id"],
                                   reused={k: stored[k] for k in ("contents", "model", "usage")})
                    except match.InvalidOutput as exc:
                        # Only if match.parse got stricter than when the answer was stored. Say so, then
                        # ask the model as usual, but through the health gate: a reuse claim skipped it,
                        # and a down server answered "deferred", which retried at once in a tight loop.
                        outs = []
                        self.log.error("stored_answer_unreadable", evaluation_id=c.evaluation_id,
                                       from_evaluation_id=stored["from_evaluation_id"], error=str(exc)[:300])
                        if not await self.gate.available(cfg):
                            store.release(self.conn, c, spend_attempt=False,
                                          error="deferred: stored answer unreadable and the model is not available",
                                          now=self.now_ms())
                            return None  # nothing ran: the worker loop waits instead of claiming it again at once
                sample_attempts: list[int] = []
                while len(outs) < n:  # each sample (a reused answer has them all): one retry on schema-invalid output
                    out = None
                    for attempt in (1, 2):
                        if self.before_call is not None:
                            await self.before_call()
                        self.calls += 1
                        result = await self.client.chat(cfg, msgs, fmt)
                        self.gate.call_ok(cfg)
                        attempts.append({"content": result.content, "finish_reason": result.finish_reason,
                                         "usage": result.usage, "seconds": result.seconds, "model": result.model_reported})
                        # A runaway answer (2026-11-10, Nash: "R1444..." repeated until the output limit) and an
                        # answer naming requirements the request never had get the same one retry as invalid output:
                        # the request is the same, and the next sample usually answers normally.
                        if result.finish_reason == "length":
                            attempts[-1]["error"] = f"finish_reason=length at max_tokens={cfg.max_tokens}"
                            continue
                        try:
                            out = match.parse(result.content)
                            stray = vote.per_requirement(out, labels)[1]
                            if stray:
                                raise match.InvalidOutput(f"requirement labels the request never had: {stray[0][:20]!r}")
                            break
                        except match.InvalidOutput as exc:
                            out = None
                            attempts[-1]["error"] = str(exc)
                    if out is None:
                        kind = "budget_exhausted" if attempts[-1]["finish_reason"] == "length" else "invalid_output"
                        return self._fail(c, kind, attempts[-1]["error"], attempts)
                    outs.append(out)
                    sample_attempts.append(len(attempts) - 1)
                found = [vote.per_requirement(o, labels) for o in outs]
                model_matches, votes = vote.combine(by_model, [f[0] for f in found], labels,
                                                    vote.e4_judge(snap, rules, self.now_ms()))
                claims = outs[0].inferred_claims  # the first sample's, as with one answer: the inbox is not tripled
                raw.update(labels=labels, unknown_requirement_labels=found[0][1], duplicate_matches=found[0][2])
                if n > 1:
                    raw.update(samples=n, votes=votes)
                if sample_attempts:
                    raw.update(sample_attempts=sample_attempts)
            model_reported = attempts[-1]["model"] if attempts else (raw.get("reused") or {}).get("model")
            counts = store.persist_done(self.conn, c, reqs, fact_matches, model_matches, skipped, claims, raw,
                                        model_reported, self.now_ms(), prep.sha)
        except asyncio.CancelledError:
            store.release(self.conn, c, spend_attempt=False, error="agent stopping", now=self.now_ms())
            raise
        except InferenceError as exc:
            if exc.kind in ("unavailable", "capped"):
                # A cloud config that is out moves the matching step to its fallback: the next sync()
                # supersedes this row and queues the job on the fallback config (store._STALE_PENDING).
                self.gate.mark_down(cfg, exc.detail, capped=exc.kind == "capped")
                status = store.release(self.conn, c, spend_attempt=False, error=f"deferred: {exc.detail}", now=self.now_ms())
                self.log.info("evaluation_deferred", evaluation_id=c.evaluation_id, job_id=c.job_id, status=status)
                return "deferred"
            if exc.kind == "context_overflow":
                return self._fail(c, "context_overflow", exc.detail, attempts or None)
            status = store.release(self.conn, c, spend_attempt=True, error=f"{exc.kind}: {exc.detail}"[:1000], now=self.now_ms())
            self.log.warning("evaluation_attempt_failed", evaluation_id=c.evaluation_id, job_id=c.job_id, error=exc.kind,
                             status=status)
            if status == "failed":
                self.on_events()
            return f"attempt_failed:{status}"
        except Exception as exc:  # E4-E6/persist bug: this evaluation fails visibly, the loop goes on
            self.log.error("evaluation_internal_error", evaluation_id=c.evaluation_id, error=f"{type(exc).__name__}: {exc}")
            return self._fail(c, "internal_error", f"{type(exc).__name__}: {exc}", attempts or None)
        self.log.info("evaluation_done", evaluation_id=c.evaluation_id, job_id=c.job_id,
                      seconds=round(time.perf_counter() - t0, 1), model_calls=len(attempts),
                      reused_from=raw.get("reused_from"), **counts)
        self.on_events()
        return "done"

    def _fail(self, c: store.Claim, kind: str, detail: str, attempts: list[dict] | None) -> str:
        store.persist_failed(self.conn, c, kind, detail, {"attempts": attempts} if attempts else None, self.now_ms())
        self.log.warning("evaluation_failed", evaluation_id=c.evaluation_id, job_id=c.job_id, error=kind)
        self.on_events()
        return f"failed:{kind}"
