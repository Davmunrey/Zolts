#!/usr/bin/env python3
"""Break each guard on purpose, and require a test to notice.

Every guard in this repository was verified once, by hand, at the moment it was
written: change the line, watch a test fail, change it back. That verification
is not repeatable, and a guard erodes silently — somebody simplifies it, the
test still passes because it asserts the wrong thing, and the protection is
gone with a green build. It has happened here twice (D-17, D-26), both times to
a test that had been watched to fail once.

**This is not a mutation coverage measurement.** It does not generate mutants,
it does not sample, and it says nothing about the code it does not name. It
re-proves a curated list of guards whose failure would be expensive, which is
a smaller claim and an honest one. `docs/24` VER-1 keeps the larger item open.

Two rules make it worth running:

* A mutation whose target string is no longer in the file is an **error**, not
  a skip. Code moving under a mutation is exactly when the check stops being
  applied, and skipping quietly is how a suite of guards becomes decoration.
* A mutation whose guard could not run is the same error wearing a different
  coat. Eight of these guards live in `requires_db` tests, and a skip exits
  zero — so run without a database this script reported eight survivors on
  code that was never wrong (D-71). It now refuses to report on a target whose
  tests need a database it has not got, and never counts an unrun test as a
  guard that failed to bite. Note that a *file-level* pass is not enough
  evidence either: `tests/test_metrics.py` holds five tests that need no
  database and five that do, so five passes beside five skips looked exactly
  like a guard surviving.
* It refuses to run against a dirty working tree. It edits source files and
  restores them; doing that on top of uncommitted work risks losing it.

    python3 scripts/mutation_check.py            # all of them
    python3 scripts/mutation_check.py audience   # the ones whose id matches
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Mutation:
    id: str
    claim: str          # the property, in the words the product uses for it
    path: str
    find: str
    replace: str
    tests: str          # what must fail once the guard is broken


MUTATIONS = (
    Mutation(
        id="admission-at-the-choke-point",
        claim="a program is admitted where it is stored, not in one of five callers",
        path="runtime/repo/programs.py",
        find="    admission.check(spec, key, _inherited_policy(cur, tenant_id))\n",
        replace="",
        tests="tests/test_admission.py"),
    Mutation(
        id="a-version-is-written-once",
        claim="republishing a live version with different content is refused",
        path="runtime/repo/programs.py",
        find='"   where program.spec_hash = excluded.spec_hash"',
        replace='""',
        tests="tests/test_product_invariants.py"),
    Mutation(
        id="a-decision-carries-a-reason",
        claim="every policy decision records why, not only allow or deny",
        path="runtime/repo/ledger.py",
        find='    if not (rationale or "").strip():',
        replace="    if False:",
        tests="tests/test_product_invariants.py"),
    Mutation(
        id="deals-must-be-answerable",
        claim="an audience that excludes open deals refuses until a CRM delivers some",
        path="runtime/engine/audience.py",
        find="    if relies_on_deals(sql) and not deals_are_answerable(cur):",
        replace="    if False:",
        tests="tests/test_opportunity.py"),
    Mutation(
        id="an-audience-calls-only-listed-functions",
        claim="an audience cannot call a function that changes which tenant it reads",
        path="runtime/engine/audience_sql.py",
        find='    if kind == "name" and text.lower() not in FUNCTIONS | SYNTAX:',
        replace="    if False:",
        tests="tests/test_audience.py"),
    Mutation(
        id="a-carriage-return-ends-a-comment",
        claim="a call cannot hide behind a comment PostgreSQL has already closed",
        path="runtime/engine/audience_sql.py",
        find=r"--[^\n\r]*",
        replace=r"--[^\n]*",
        tests="tests/test_audience.py"),
    Mutation(
        id="an-audience-that-moves-tenant-is-discarded",
        claim="a query that changed the tenant returns nothing and is rolled back",
        path="runtime/engine/audience.py",
        find="            if _tenant(cur) != bound:",
        replace="            if False:",
        tests="tests/test_audience.py"),
    Mutation(
        id="a-previous-key-still-opens",
        claim="a credential sealed under the old key opens during a rotation",
        path="runtime/crypto.py",
        find="    for candidate in (ring.primary, *ring.previous):",
        replace="    for candidate in (ring.primary,):",
        tests="tests/test_key_rotation.py"),
    Mutation(
        id="liveness-can-fail",
        claim="a failing signal answers 503, because a monitor reads the status code",
        path="runtime/api/app.py",
        find='        if not body["draining"]:\n            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE\n',
        replace="",
        tests="tests/test_hardening.py"),
    Mutation(
        id="only-priced-fields-are-bought",
        claim="a program may only buy enrichment fields the price list carries",
        path="runtime/engine/enrich_step.py",
        find='BUYABLE = ("email", "phone", "firmographics")',
        replace='BUYABLE = ("email", "phone", "firmographics", "tech_stack")',
        tests="tests/test_enrich_step.py"),
    Mutation(
        id="an-unreadable-payload-is-not-an-outage",
        claim="a payload that cannot answer the trigger is a non-match, not a 500",
        path="runtime/engine/triggers.py",
        find="    except TypeError as exc:",
        replace="    except NotImplementedError as exc:",
        tests="tests/test_signal_payloads.py"),
    Mutation(
        id="the-stricter-quiet-window-wins",
        claim="a policy override never buys a program more sending hours than the pack",
        path="zolts/policy.py",
        find="        if _quiet_span(window) > _quiet_span(rule.quiet_hours):",
        replace="        if True:",
        tests="tests/test_policy_overrides.py"),
    Mutation(
        id="a-tick-without-the-cron-secret-is-refused",
        claim="the scheduled routes run nothing for a caller without the cron's bearer",
        path="runtime/serverless.py",
        find='    if not hmac.compare_digest(presented, f"Bearer {secret}".encode()):',
        replace="    if False:",
        tests="tests/test_serverless.py"),
    Mutation(
        id="a-dead-worker-is-not-a-draining-deployment",
        claim="liveness fails when nothing has ticked, however empty the outbox is",
        path="runtime/liveness.py",
        find="    if last is None:\n        live.add(\"worker ticking\", False,",
        replace="    if last is None:\n        live.add(\"worker ticking\", True,",
        tests="tests/test_hardening.py"),
    Mutation(
        id="an-unresolvable-comparison-has-no-verdict",
        claim="a report declares no effect while either arm holds fewer than five conversions",
        path="zolts/report.py",
        find="        if not self.resolvable:\n            return NOT_RESOLVABLE\n",
        replace="        if False:\n            return NOT_RESOLVABLE\n",
        tests="tests/test_incrementality_report.py"),
    Mutation(
        id="a-percentage-score-is-not-certainty",
        claim="a provider that scores out of a hundred is not reported as certain",
        path="runtime/connectors/declarative_provider.py",
        find="float(raw) / _scale_of(lookup.field,\n                                                                         declared)",
        replace="float(raw)",
        tests="tests/test_provider_documents.py"),
    Mutation(
        id="a-conversion-outside-the-window-does-not-count",
        claim="a programme's metric stops counting when its window closes",
        path="runtime/api/console.py",
        find='        "   and o.occurred_at < e.entered_at + make_interval(days => %s)"\n'
             '        " group by e.variant",\n'
             '        (program_id, list(metric.events), metric.window_days))',
        replace='        " group by e.variant",\n'
                '        (program_id, list(metric.events)))',
        tests="tests/test_metrics.py"),
    Mutation(
        id="the-gate-decides-under-the-published-pack",
        claim="a send is judged by the pack that was published, not the one in this release",
        path="runtime/engine/gate.py",
        find="pack=policy_packs.rules_of(pack_row),",
        replace="pack=None,",
        tests="tests/test_policy_packs.py"),
    Mutation(
        id="the-accent-never-enters-a-data-region",
        claim="inside a chart, table or figure colour means a measurement, and the "
              "brand accent is barred from those regions (ADR-045)",
        path="design/console.html",
        find=".kpi .v.live{color:var(--live)}",
        replace=".kpi .v.live{color:var(--accent)}",
        tests="tests/test_brand.py"),
    Mutation(
        id="the-lift-is-rendered-in-the-panels-precision",
        claim="a frozen report's lift reaches the screen in percentage points to "
              "two decimals, the unit every other figure in the panel is in (D-58)",
        path="runtime/api/console.py",
        find='else round(primary["lift"] * 100, 2)),',
        replace='else round(primary["lift"] * 100, 3)),',
        tests="tests/test_survivors.py"),
    Mutation(
        id="a-baseline-date-is-exactly-ten-characters",
        claim="the baseline window a partner signs a letter against holds ISO dates "
              "and refuses one character more (D-58)",
        path="runtime/api/schemas.py",
        find="    window_start: str = Field(min_length=10, max_length=10)\n",
        replace="    window_start: str = Field(min_length=10, max_length=11)\n",
        tests="tests/test_survivors.py"),
    Mutation(
        id="every-documented-threshold-is-a-rule",
        claim="the reply-rate alarm docs/09 calls non-negotiable fires at the 2% "
              "the document names, and not only at the 1% below it (D-87)",
        path="zolts/deliverability.py",
        find="""    ("reply.alarm",        "reply_rate",       0.02,   Health.ALARM,
     "reply rate below 2%"),
""",
        replace="",
        tests="tests/test_operating_thresholds.py"),
    Mutation(
        id="an-advisory-alarm-costs-no-capacity",
        claim="a weak reply rate is reported and does not halve a mailbox, and a "
              "collapsed one still does — the two bounds of one docs/09 row mean "
              "different things (D-87)",
        path="zolts/deliverability.py",
        find='ADVISORY = frozenset({"reply.alarm"})',
        replace="ADVISORY = frozenset()",
        tests="tests/test_operating_thresholds.py"),
    Mutation(
        id="a-compliance-claim-cannot-outrun-the-code",
        claim="a GDPR obligation docs/11 marks Not built stays unimplemented, "
              "so the day one ships the page is corrected rather than quietly "
              "overtaken (D-89)",
        path="docs/11-compliance-and-governance.md",
        find="| Retention | **Not built** |",
        replace="| Retention | **Built** |",
        tests="tests/test_compliance_claims.py"),
    Mutation(
        id="the-disclosure-check-is-off-and-the-page-says-so",
        claim="requires_ai_disclosure defaults off at every call site, which is "
              "what docs/11 tells a reader, so switching it on turns the page "
              "red instead of leaving it wrong (D-90)",
        path="runtime/engine/generate.py",
        find="        requires_ai_disclosure: bool = False) -> Generated:",
        replace="        requires_ai_disclosure: bool = True) -> Generated:",
        tests="tests/test_compliance_claims.py"),
    Mutation(
        id="the-disclosure-marker-is-required-where-the-pack-says",
        claim="the shipped pack requires an AI-disclosure marker in the EU "
              "jurisdictions it covers, and a message without one reaches a "
              "person instead of a prospect (D-90, decision 55)",
        path="zolts/policy.py",
        find='        suppression_lists=("robinson_list_es",),\n        ai_disclosure=True,',
        replace='        suppression_lists=("robinson_list_es",),',
        tests="tests/test_ai_disclosure.py"),
    Mutation(
        id="a-newer-shipped-pack-takes-the-seat",
        claim="a release that changes the shipped pack changes what a running "
              "deployment decides under, rather than migrating and leaving the "
              "old rules in place (D-91)",
        path="runtime/policy_packs.py",
        find="    governs = active is None or (\n"
             "        active[\"published_by\"] == SHIPPED and active[\"digest\"] != digest)",
        replace="    governs = active is None",
        tests="tests/test_policy_packs.py"),
    Mutation(
        id="the-frequency-cap-counts-a-person",
        claim="the touches-per-week cap counts a person across every programme "
              "and channel, not an account's enrolment in one of them (D-92)",
        path="runtime/engine/gate.py",
        find='    touches_week = ledger.touches_this_week(cur, str(person["id"]))',
        replace="    touches_week = 0",
        tests="tests/test_frequency_cap.py"),
    Mutation(
        id="a-sent-touch-names-its-person",
        claim="the worker records who a sent touch reached, without which the "
              "cap counts nothing and the only symptom is a fourth message "
              "in a week (D-92)",
        path="runtime/engine/worker.py",
        find='            mailbox_id=mailbox_id, person_id=str(person["id"]) if person else None)',
        replace="            mailbox_id=mailbox_id)",
        tests="tests/test_frequency_cap.py"),
    Mutation(
        id="the-agent-layer-page-cannot-outrun-the-agents",
        claim="an agent docs/08 marks Not built stays unbuilt, so the day one "
              "ships the page is corrected rather than quietly overtaken (D-93)",
        path="docs/08-ai-agent-layer.md",
        find="| **Strategist** | **Not built** |",
        replace="| **Strategist** | **Built** |",
        tests="tests/test_agent_layer_claims.py"),
    Mutation(
        id="a-programme-may-not-loosen-its-archetype",
        claim="the overlay resolver runs at the publish choke point against the "
              "tenant's blueprint, so a programme cannot widen what its archetype "
              "permits — it had no caller at all until D-94",
        path="runtime/repo/programs.py",
        find="    admission.check(spec, key, _inherited_policy(cur, tenant_id))",
        replace="    admission.check(spec, key)",
        tests="tests/test_inherited_policy.py"),
    Mutation(
        id="the-time-to-touch-target-is-the-strict-bound-docs-06-publishes",
        claim="every target in docs/06's time-to-touch table is read as the "
              "strict `p95 <` the document writes, so a tier sitting exactly on "
              "its contractual bound misses it rather than passing (D-97)",
        path="zolts/latency.py",
        find="    return Verdict.MEETS if p95_minutes < target else Verdict.MISSES",
        replace="    return Verdict.MEETS if p95_minutes <= target else Verdict.MISSES",
        tests="tests/test_time_to_touch_sla.py"),
    Mutation(
        id="an-unmeasured-sla-stage-is-never-reported-as-met",
        claim="every time-to-touch stage docs/06 targets has a probe, and the "
              "page's status table has to agree in both directions — a stage "
              "losing its probe fails rather than reading as met (D-97, SIG-1)",
        path="zolts/latency.py",
        find="MEASURED: frozenset[Stage] = frozenset({Stage.AVAILABLE, Stage.PROPOSED,",
        replace="MEASURED: frozenset[Stage] = frozenset({Stage.PROPOSED,",
        tests="tests/test_time_to_touch_sla.py"),
    Mutation(
        id="the-push-path-stamps-when-the-payload-arrived",
        claim="`POST /v1/signals` records when the request reached this runtime, "
              "without which docs/06's first SLA column has a column and no data "
              "(SIG-1)",
        path="runtime/api/app.py",
        find="                result = enroll.ingest(cur, principal.tenant_id, received_at=received_at,",
        replace="                result = enroll.ingest(cur, principal.tenant_id,",
        tests="tests/test_time_to_touch_sla.py"),
    Mutation(
        id="the-watching-pass-stamps-when-the-batch-arrived",
        claim="the detection loop records when the source handed the batch back, "
              "so the arrival stage measures this runtime's work rather than the "
              "source's (SIG-1)",
        path="runtime/watch.py",
        find="                                received_at=received_at)",
        replace="                                received_at=None)",
        tests="tests/test_time_to_touch_sla.py"),
    Mutation(
        id="the-document-says-the-scheme-the-stylesheet-paints",
        claim="the console document reads its colour scheme off the surface's own "
              "canvas token, so it cannot go back to telling the browser the "
              "opposite of what the page paints (D-99)",
        path="runtime/surface.py",
        find='    return "light" if 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.5 else "dark"',
        replace='    return "dark"',
        tests="tests/test_deploy_drift.py"),
    Mutation(
        id="something-compares-production-with-main",
        claim="the static build stamps the page it builds, without which the drift "
              "check cannot tell a stale production from a current one — thirty-nine "
              "green runs over a build weeks old (D-100)",
        path="scripts/build_site.py",
        find="    rendered = document(inject(source, fixture), build=build_id(source),",
        replace="    rendered = document(inject(source, fixture),",
        tests="tests/test_deploy_drift.py"),
    Mutation(
        id="a-token-target-counts-only-token-spend",
        claim="docs/08's cost per contact counts the model kinds only, so a data "
              "supplier's invoice cannot reach a target about tokens (AGENT-4)",
        path="zolts/agentcost.py",
        find='MODEL_KINDS: frozenset[str] = frozenset({"agent.generate", "agent.dossier"})',
        replace='MODEL_KINDS: frozenset[str] = frozenset({"agent.generate", "agent.dossier", "enrich.email"})',
        tests="tests/test_agent_cost_per_contact.py"),
    Mutation(
        id="the-cost-denominator-is-a-person-not-a-touch",
        claim="a contact reached three times is one contact touched, so the "
              "margin number cannot be divided down by sending more (AGENT-4)",
        path="runtime/metering.py",
        find='        "select count(distinct t.person_id) as contacts,"',
        replace='        "select count(t.person_id) as contacts,"',
        tests="tests/test_agent_cost_per_contact.py"),
    Mutation(
        id="the-human-task-queue-has-a-screen-that-reaches-it",
        claim="the rail entry for the human task queue reaches its renderer, "
              "without which the queue is a link to nothing and the work nobody "
              "can see is work nobody does",
        path="design/console.html",
        find='  if (state.view === "tasks"){ renderTasks(); return; }',
        replace='  if (state.view === "tasks"){ return; }',
        tests="tests/test_task_queue_view.py"),
    Mutation(
        id="the-worklist-is-ranked-by-cost-not-by-recency",
        claim="Today ranks what needs a person by what ignoring it costs, so an "
              "irreversible sending alarm cannot be pushed below a draft "
              "waiting for approval by arriving earlier",
        path="zolts/attention.py",
        find='    return sorted(items, key=lambda item: RANK[kind(item["kind"]).key])',
        replace="    return list(items)",
        tests="tests/test_attention.py"),
    Mutation(
        id="a-live-cut-off-is-never-called-a-clean-resume",
        claim="`assess` reads metrics and never reads the paused column, so its "
              "PAUSED is a rate still at or over one of docs/09's two cut-offs "
              "— the strongest objection there is, not a restatement of state. "
              "Reading it the other way makes the most dangerous resume in the "
              "product the one the console calls ordinary",
        path="zolts/sendingcontrol.py",
        find="    if verdict.health is Health.PAUSED:\n"
             "        return Resumption.WILL_RETRIP",
        replace="    if verdict.health is Health.PAUSED:\n"
                "        return Resumption.CLEAN",
        tests="tests/test_sending_control.py"),
    Mutation(
        id="pausing-a-mailbox-cannot-launder-the-domains-history",
        claim="the rate that decides a resume counts every mailbox on the "
              "domain, so a domain that tripped the complaint cut-off cannot "
              "read as recovered the moment somebody pauses the mailbox that "
              "did it",
        path="runtime/sendingcontrol.py",
        find='        " where m.domain = %s",',
        replace='        " where m.domain = %s and not m.paused",',
        tests="tests/test_sending_control.py"),
    Mutation(
        id="stopping-a-send-requires-a-written-reason",
        claim="a stop records who and why, because an audit row that says "
              "somebody stopped the sending and not why is the row read back "
              "during the next incident by a person who needs the missing half",
        path="runtime/sendingcontrol.py",
        find="    refusal = refuse_reason(reason)\n"
             "    if refusal is not None:\n"
             "        return Outcome(Act.PAUSE, name, refusal=refusal)",
        replace="    refusal = None",
        tests="tests/test_sending_control.py"),
    Mutation(
        id="a-revived-action-keeps-the-key-it-already-had",
        claim="a revive re-runs with the action's own idempotency key, which is "
              "what an expired lease already relies on — a new key would be a "
              "second send with nothing to deduplicate it against, and "
              "invariant 2 exists to prevent exactly that",
        path="runtime/repo/actions.py",
        find='        " run_after = now(), updated_at = now()"',
        replace='        " idempotency_key = gen_random_uuid()::text,"\n'
                '        " run_after = now(), updated_at = now()"',
        tests="tests/test_outbox_recovery.py"),
    Mutation(
        id="only-a-dead-action-can-be-revived",
        claim="a pending action is already coming and a succeeded one is done, "
              "so reviving either is a second send with no failure behind it; "
              "reviving a cancelled one retries a policy decision, which for a "
              "suppression is contacting somebody who asked not to be",
        path="runtime/repo/actions.py",
        find="        \" where id = %s and state = 'dead' returning *\", (action_id,))\n"
             "    return one(cur)\n\n\ndef discard",
        replace="        \" where id = %s returning *\", (action_id,))\n"
                "    return one(cur)\n\n\ndef discard",
        tests="tests/test_outbox_recovery.py"),
    Mutation(
        id="a-bought-field-names-the-basis-somebody-chose",
        claim="the legal basis is recorded against every value bought and "
              "cannot be reconstructed later, so the screen refuses to buy "
              "until a person picks one — a field the surface fills in "
              "silently records the surface's default, not a decision",
        path="design/console.html",
        find="      if (!state.basis){",
        replace="      if (false){",
        tests="tests/test_enrichment_buying.py"),
    Mutation(
        id="the-screen-quotes-the-price-list-not-its-own-copy",
        claim="every enrichment price the console shows is read out of "
              "`zolts.billing`, so a screen that spends a data budget cannot "
              "quote a stale price the day the list changes",
        path="runtime/api/console.py",
        find='            **{field: float(billing.CREDITS[f"enrich.{field}"])\n'
             '               for field in ("email", "phone", "firmographics")},',
        replace='            **{"email": 8.0, "phone": 25.0, "firmographics": 4.0},',
        tests="tests/test_enrichment_buying.py"),
    Mutation(
        id="an-accounts-signal-belongs-to-its-members",
        claim="a signal or enrolment on an account is on its members' timeline, "
              "because that is how the send reached them — leaving account rows "
              "out shows a contact who received three emails and nothing that "
              "explains one",
        path="runtime/timeline.py",
        find='"    or (s.entity_type = \'account\' and s.entity_id = any(%s::uuid[]))"',
        replace='"    or false"',
        tests="tests/test_timeline.py"),
    Mutation(
        id="effect-sits-above-cause-within-one-instant",
        claim="within one instant the touch reads above the decision that "
              "allowed it, so top-down the reader sees what happened and then "
              "why; a timeline sorted by time alone puts the why first half the "
              "time and the reader stops trusting the order",
        path="zolts/timeline.py",
        find='    return sorted(events, key=lambda e: (e["at"], BY_KEY[e["kind"]].rank),',
        replace='    return sorted(events, key=lambda e: (e["at"], 0),',
        tests="tests/test_timeline.py"),
    Mutation(
        id="an-unanswerable-audience-is-never-previewed-as-zero",
        claim="an audience the runtime cannot evaluate is reported as that, "
              "never as zero: a quiet programme and a broken one look identical "
              "on a tile and are opposite in consequence",
        path="runtime/preview.py",
        find="    except audience.AudienceError as exc:\n        return unanswerable(as_of, str(exc))",
        replace="    except audience.AudienceError as exc:\n        subjects = []",
        tests="tests/test_preview.py"),
    Mutation(
        id="the-holdout-is-held-out-of-the-forecast",
        claim="only the treatment arm is reached, so a forecast that counted "
              "the control arm as sends would overstate the week by exactly the "
              "number the measurement is built on",
        path="runtime/preview.py",
        find="        sends_at_most=sends_in_week_one(steps, treatment),",
        replace="        sends_at_most=sends_in_week_one(steps, len(subjects)),",
        tests="tests/test_preview.py"),
    Mutation(
        id="a-signal-that-never-fired-still-has-a-row",
        claim="every catalogue signal has a row in the funnel, the silent ones "
              "included: a signal that fired zero times is the one the operator is "
              "paying for and getting nothing from",
        path="zolts/signalfunnel.py",
        find="    keys = set(catalogue) | set(counts)",
        replace="    keys = set(counts)",
        tests="tests/test_signal_funnel.py"),
    Mutation(
        id="a-conversion-outside-the-window-is-not-counted",
        claim="a conversion counts inside the programme's declared window of "
              "enrolment and nowhere else",
        path="zolts/signalfunnel.py",
        find="    return entered_at <= occurred_at < entered_at + timedelta(days=window_days)",
        replace="    return entered_at <= occurred_at",
        tests="tests/test_signal_funnel.py"),
    Mutation(
        id="the-window-is-the-programmes-not-the-default",
        claim="the funnel judges a conversion by the metric and window the "
              "programme declared, never by the default every programme can fall "
              "back to",
        path="runtime/signalfunnel.py",
        find="        return metrics.resolve(experiment.get(\"primary_metric\"))",
        replace="        return metrics.DEFAULT",
        tests="tests/test_signal_funnel.py"),
    Mutation(
        id="no-rate-under-the-floor-the-experiment-accepts",
        claim="a step with fewer positive replies than the floor shows the count "
              "and no rate, because a rate computed from a guess looks precise and "
              "is not",
        path="zolts/replyrates.py",
        find="    if count < floor:",
        replace="    if count < 0:",
        tests="tests/test_reply_rates.py"),
    Mutation(
        id="a-reply-is-credited-to-the-step-it-answered",
        claim="a positive reply is credited to the last step sent before it, not "
              "to the first step of the play",
        path="runtime/replyrates.py",
        find="     order by t.sent_at desc limit 1) last on true",
        replace="     order by t.sent_at asc limit 1) last on true",
        tests="tests/test_reply_rates.py"),
    Mutation(
        id="the-figures-are-checked-against-the-digest-they-quote",
        claim="a report whose figures no longer hash to the digest it quotes is not "
              "verified, whatever its signature says",
        path="zolts/reportsig.py",
        find="    if recomputed != digest:",
        replace="    if False:",
        tests="tests/test_report_signing.py"),
    Mutation(
        id="the-signature-covers-the-prose",
        claim="the rendered document is bound by the signature, so prose edited after "
              "freezing is refused even though the figures stand",
        path="zolts/reportsig.py",
        find='    return json.dumps({"digest": digest, "rendered_sha256": rendered_hash(rendered)},',
        replace='    return json.dumps({"digest": digest, "rendered_sha256": ""},',
        tests="tests/test_report_signing.py"),
    Mutation(
        id="fresh-data-never-lands-on-a-field-the-operator-is-typing-in",
        claim="a re-render waits while the editor is open or a field has the cursor, "
              "because replacing a half-typed reason from under it is the reload this "
              "removes, one keystroke at a time",
        path="design/console.html",
        find="  if (busy()) return false;",
        replace="  if (false) return false;",
        tests="tests/test_console_live.py"),
    Mutation(
        id="a-quiet-console-pays-a-304-not-a-render",
        claim="the console endpoint answers 304 to the ETag it served, so a poll on an "
              "unchanged model is one small request",
        path="runtime/api/app.py",
        find='        if request.headers.get("if-none-match") == tag:',
        replace='        if False:',
        tests="tests/test_console_live.py"),
    Mutation(
        id="a-stale-row-does-not-stop-the-batch",
        claim="each row of a batch runs under its own savepoint, so a row that fails "
              "is a named refusal and the rest proceed",
        path="runtime/batches.py",
        find="            with cur.connection.transaction():",
        replace="            if True:",
        tests="tests/test_batches.py"),
    Mutation(
        id="the-batchs-reason-is-recorded-on-every-row",
        claim="one reason for the batch is written into every done row's audit entry, "
              "so which forty and why is a where clause",
        path="runtime/batches.py",
        find='                     detail={"reason": reason, "batch": batch_id, "action_id": action_id})',
        replace='                     detail={"batch": batch_id, "action_id": action_id})',
        tests="tests/test_batches.py"),
    Mutation(
        id="a-command-that-does-nothing-is-refused",
        claim="a palette command whose handler has an empty body fails a test, "
              "so D-38 cannot come back through the palette",
        path="design/console.html",
        find='    { label: "Toggle live only", key: "L", run: function(){ show("programs"); '
             'document.getElementById("f-live").click(); } },',
        replace='    { label: "Toggle live only", key: "L", run: function(){} },',
        tests="tests/test_console_palette.py"),
    Mutation(
        id="a-screen-added-to-the-console-is-reachable-from-the-palette",
        claim="the palette lists screens from the view registry, so a screen added "
              "to the console is reachable from the keyboard the day it exists",
        path="design/console.html",
        find="  return Object.keys(VIEWS).map(function(view){",
        replace='  return ["today", "programs"].map(function(view){',
        tests="tests/test_console_palette.py"),
    Mutation(
        id="the-panel-comes-to-the-thumb",
        claim="after a plain tap on a phone the panel with the decision on it "
              "scrolls into view instead of changing below the fold",
        path="design/console.html",
        find='  detail.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });\n',
        replace="",
        tests="tests/test_console_phone.py"),
    Mutation(
        id="a-decision-is-sized-for-a-thumb",
        claim="the buttons that decide are forty pixels tall on a phone, "
              "not the twenty-six a pointer needs",
        path="design/console.html",
        find="  .dactions .btn,.actf .btn,.batch .btn{height:40px; padding:0 16px; font-size:13px}",
        replace="  .dactions .btn,.actf .btn,.batch .btn{height:26px; padding:0 10px; font-size:12px}",
        tests="tests/test_console_phone.py"),
    Mutation(
        id="a-tile-without-a-sentence-fails",
        claim="a tile whose label has no definition in the registry fails a test "
              "before it reaches a meeting",
        path="design/console.html",
        find='  "Waiting for a person": "Proposals in draft or needs_human right now, from proposal: the gate declined to send them unattended.",\n',
        replace="",
        tests="tests/test_console_definitions.py"),
    Mutation(
        id="a-definition-is-on-the-number-not-in-a-document",
        claim="every tile carries its definition on the element, where hover and "
              "a tap can reach it",
        path="design/console.html",
        find="""    return '<div class="kpi"' + defAttrs(tile.label) + '><div class="k">' + esc(tile.label) + '</div>'\n""",
        replace="""    return '<div class="kpi"><div class="k">' + esc(tile.label) + '</div>'\n""",
        tests="tests/test_console_definitions.py"),
    Mutation(
        id="the-guide-leaves-when-a-programme-goes-live",
        claim="the first-run guide is shown until a programme is live and not after",
        path="zolts/firstrun.py",
        find='    show = not any(s == "live" for s in statuses)\n',
        replace="    show = True\n",
        tests="tests/test_firstrun.py"),
    Mutation(
        id="a-connection-in-error-is-not-connected",
        claim="a credential the provider refused does not count as a connected CRM",
        path="zolts/firstrun.py",
        find='    active = [c for c in connections if c.get("status") == CONNECTED]\n',
        replace='    active = [c for c in connections if c.get("status") in (CONNECTED, "error")]\n',
        tests="tests/test_firstrun.py"),
    Mutation(
        id="a-blank-panel-is-refused",
        claim="a screen side with nothing to show says so; an empty string is not a state",
        path="design/console.html",
        find="  if (!p){ detail.innerHTML = noProgrammePanel(); return; }\n",
        replace='  if (!p){ detail.innerHTML = ""; return; }\n',
        tests="tests/test_console_states.py"),
    Mutation(
        id="an-empty-state-says-what-the-runtime-is-doing",
        claim="an empty worklist names what is live, queued and watched, not nothing",
        path="design/console.html",
        find='    list.innerHTML = empty("Nothing needs a person. " + nf(idle.live || 0)\n',
        replace='    list.innerHTML = empty("" + nf(idle.live || 0)\n',
        tests="tests/test_console_states.py"),
    Mutation(
        id="the-tertiary-ink-meets-the-contrast-floor",
        claim="the smallest ink on the console meets the AA floor on every surface it is drawn on",
        path="design/console.html",
        find="--ink-tertiary:#5f5f63",
        replace="--ink-tertiary:#6f6f72",
        tests="tests/test_console_a11y.py"),
    Mutation(
        id="arrow-keys-move-on-every-view",
        claim="ArrowDown moves the pointer of the list on screen, never the programme list over it",
        path="design/console.html",
        find='  if (e.key === "j" || e.key === "ArrowDown"){ e.preventDefault(); stepRow(1); }\n',
        replace='  if (e.key === "j" || e.key === "ArrowDown"){ e.preventDefault(); move(1); }\n',
        tests="tests/test_console_a11y.py"),
)

def _dirty() -> bool:
    """Modified tracked files only.

    An untracked new file is not at risk from writing and restoring a tracked
    one, and refusing to run because of it would make this script unusable in
    the pull request that adds it.
    """
    out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                         capture_output=True, text=True).stdout.splitlines()
    return any(not line.startswith("??") for line in out)


PASSED, FAILED, NOTHING_RAN = "passed", "failed", "nothing ran"
_OUTCOME = re.compile(r"(\d+) (passed|failed|error)")


def _needs_a_database(target: str) -> bool:
    """Whether this target holds tests marked `db`.

    Asked by collecting, not by reading the file: the marker travels through
    `requires_db` and through `pytestmark`, and a grep for either would miss
    the third way somebody adds it next year.
    """
    result = subprocess.run(
        [sys.executable, "-m", "pytest", target, "--collect-only", "-q",
         "-m", "db", "-p", "no:cacheprovider", "-p", "no:randomly"],
        cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
    return bool(re.search(r"(\d+)/\d+ tests collected", result.stdout)
                or re.search(r"^\d+ tests? collected", result.stdout, re.M))


def _run_tests(target: str) -> str:
    """`passed`, `failed`, or `nothing ran`.

    Passing under a mutation is the failure this script looks for. A target
    whose tests all skipped is neither: nothing was checked, and reporting it
    as a survivor blames the code for the absence of a database. Read from
    pytest's own summary rather than its exit code, because a file of skips
    exits zero exactly like a file of passes.
    """
    env = {**os.environ, "PYTHONPATH": "."}
    env.setdefault("ZOLTS_SECRET_KEY", "mutation-check-secret")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", target, "-x", "-q", "-p", "no:cacheprovider",
         "-p", "no:randomly"],
        cwd=ROOT, capture_output=True, text=True, env=env)
    ran = sum(int(n) for n, _ in _OUTCOME.findall(result.stdout))
    if not ran:
        return NOTHING_RAN
    return PASSED if result.returncode == 0 else FAILED


def check(selection: str | None = None) -> int:
    if _dirty():
        print("::error::the working tree is dirty. This script edits source files and "
              "restores them; run it on a clean tree so a crash cannot lose work.",
              file=sys.stderr)
        return 2

    chosen = [m for m in MUTATIONS if selection is None or selection in m.id]
    if not chosen:
        print(f"::error::no mutation matches '{selection}'", file=sys.stderr)
        return 2

    # Establish the premise before reporting a verdict about the code. Eight of
    # these guards are held by tests that need Postgres, and without one the
    # script used to break the guard, watch the *other* tests in the file pass,
    # and call it a survivor (D-71). A partial run is not a smaller result; it
    # is a different one, so it is refused rather than reported.
    if not os.environ.get("ZOLTS_TEST_DATABASE_URL"):
        needs = [m for m in chosen if _needs_a_database(m.tests)]
        if needs:
            print("::error::ZOLTS_TEST_DATABASE_URL is not set, and these guards are held "
                  "by tests that need Postgres: " + ", ".join(m.id for m in needs)
                  + ". Breaking them and watching the rest of their file pass is not a "
                  "result about the code. Set it, or select mutations that do not need it.",
                  file=sys.stderr)
            return 2

    survived: list[Mutation] = []
    stale: list[Mutation] = []
    unchecked: list[Mutation] = []
    for mutation in chosen:
        path = ROOT / mutation.path
        original = path.read_text()
        if mutation.find not in original:
            # The code moved. Not a pass and not a skip: the guard this
            # mutation was written for is no longer where it was, so nothing
            # here is being checked.
            stale.append(mutation)
            print(f"STALE   {mutation.id}: the target is no longer in {mutation.path}")
            continue
        path.write_text(original.replace(mutation.find, mutation.replace, 1))
        try:
            outcome = _run_tests(mutation.tests)
        finally:
            path.write_text(original)
        if outcome == FAILED:
            print(f"BITES   {mutation.id}: {mutation.claim}")
        elif outcome == NOTHING_RAN:
            unchecked.append(mutation)
            print(f"UNCHECKED {mutation.id}: {mutation.claim}")
            print(f"         every test in {mutation.tests} skipped, so nothing was "
                  f"checked. Set ZOLTS_TEST_DATABASE_URL to run this one")
        else:
            survived.append(mutation)
            print(f"SURVIVED {mutation.id}: {mutation.claim}")
            print(f"         broke {mutation.path} and {mutation.tests} still passed")

    checked = len(chosen) - len(unchecked)
    bite = checked - len(survived) - len(stale)
    print(f"\n{bite}/{checked} guards bite"
          + (f", {len(unchecked)} of {len(chosen)} not checked" if unchecked else ""))
    if stale:
        print("::error::stale mutations (the code moved): "
              + ", ".join(m.id for m in stale), file=sys.stderr)
    if survived:
        print("::error::guards that did not bite: "
              + ", ".join(m.id for m in survived), file=sys.stderr)
    if unchecked:
        print("::error::guards nothing checked, because their tests all skipped: "
              + ", ".join(m.id for m in unchecked)
              + ". This is not a result about the code; set ZOLTS_TEST_DATABASE_URL",
              file=sys.stderr)
    return 1 if (survived or stale or unchecked) else 0


if __name__ == "__main__":
    raise SystemExit(check(sys.argv[1] if len(sys.argv) > 1 else None))
