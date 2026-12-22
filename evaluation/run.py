"""Run the agent tests against the real model and write evaluation/results.md.

python -m evaluation.run            all three parts
python -m evaluation.run triage     one part (triage | answers | operations | requests | feedback | quotes)

Uses about 110 model calls. It waits between calls to stay under the free rate limit.
"""
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from wasel import models  # noqa: F401
from wasel import shipments
from wasel.agents import feedback, llm, operations, requests, support, writer
from wasel.config import settings
from wasel.db import Base
from wasel.models import now
from wasel.ui import fmt_date

from . import cases

OUT = Path(__file__).parent
PAUSE = float(__import__("os").getenv("EVAL_PAUSE", "4.5"))  # seconds between model calls, to stay under free rate limits
_chat = llm.chat


def paced_chat(*args, **kwargs):
    time.sleep(PAUSE)
    for attempt in range(3):
        try:
            return _chat(*args, **kwargs)
        except llm.LLMUnavailable as exc:
            if "429" in str(exc) and attempt < 2:  # rate limit: wait and retry
                time.sleep(20)
                continue
            raise


llm.chat = paced_chat


def fresh_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def make(db, path, days_late, hours_quiet=5, origin="الرياض", dest="جدة", n=[0]):
    n[0] += 1
    c = shipments.get_or_create_customer(db, "سارة العتيبي", f"eval{n[0]}@example.com", "0500000000", dest)
    total = 3
    start = now() - timedelta(days=total + days_late)
    s = shipments.create(db, c, origin, dest, "ملابس", 2, days=total, at=start)
    last_at = now() - timedelta(hours=hours_quiet)
    for k, st in enumerate(path):
        at = last_at if k == len(path) - 1 else start + (last_at - start) * (k + 1) / (len(path) + 1)
        loc = {"in_transit": f"بين {origin} و{dest}", "at_hub": f"مركز فرز {dest}"}.get(st, dest if k > 1 else origin)
        shipments.update_status(db, s, st, loc, at=at, notify=False)
    if not path:
        s.updated_at = last_at
    db.flush()
    return s


# ---------- 1 ----------
def group(intent):
    return {"shipment_status": "shipment", "policy_question": "policy", "change_request": "person",
            "complaint": "person", "human_request": "person"}.get(intent, "other")


def run_triage():
    rows = []
    for text, person, want in cases.TRIAGE:
        try:
            t = support.triage([{"role": "user", "content": text}], "")
            got_group, got_person = group(t["intent"]), t["handoff"]
        except Exception as exc:
            got_group, got_person = f"error: {exc}"[:60], None
        rows.append({"text": text, "want_person": person, "got_person": got_person, "want": want, "got": got_group})
        print("triage", "ok " if got_person == person else "XX ", text, got_group, got_person, flush=True)
    tp = sum(r["want_person"] and r["got_person"] for r in rows)
    fp = sum((not r["want_person"]) and r["got_person"] for r in rows)
    fn = sum(r["want_person"] and not r["got_person"] for r in rows)
    return {"n": len(rows), "handoff_correct": sum(r["want_person"] == r["got_person"] for r in rows),
            "handoff_missed": fn, "handoff_extra": fp, "handoff_needed": tp + fn,
            "intent_correct": sum(r["want"] == r["got"] for r in rows), "rows": rows}


# ---------- 2 ----------
def run_answers():
    db = fresh_db()
    made = {k: make(db, p, -d, 4, o, de) for k, (p, d, o, de) in cases.SHIPMENTS.items()}
    db.commit()
    subs = {k: s.tracking_number for k, s in made.items()}
    subs |= {f"{k}_date": fmt_date(s.expected_delivery, True).split(" ", 1)[1] for k, s in made.items()}
    rows = []
    for question, must, must_not, person, lang in cases.ANSWERS:
        q = question.format(**subs)
        try:
            r = support.answer(db, [{"role": "user", "content": q}])
            text, handoff = r.text, bool(r.handoff)
        except Exception as exc:
            text, handoff = f"ERROR {exc}", None
        low = text.lower()
        groups = [[g] if isinstance(g, str) else g for g in must]
        facts_ok = all(any(x.format(**subs).lower() in low for x in g) for g in groups) and \
            not any(x.lower() in low for x in must_not)
        lang_ok = (support.is_english(text) or not any("\u0600" <= ch <= "\u06ff" for ch in text[:40])) if lang == "en" \
            else any("\u0600" <= ch <= "\u06ff" for ch in text)
        hand_ok = person is None or handoff == person
        rows.append({"q": q, "answer": text, "facts_ok": facts_ok, "lang_ok": lang_ok, "handoff_ok": hand_ok})
        print("answer", "ok " if facts_ok and lang_ok and hand_ok else "XX ", q, "=>", text[:120].replace("\n", " "), flush=True)
    return {"n": len(rows), "facts_ok": sum(r["facts_ok"] for r in rows), "lang_ok": sum(r["lang_ok"] for r in rows),
            "handoff_ok": sum(r["handoff_ok"] for r in rows),
            "all_ok": sum(r["facts_ok"] and r["lang_ok"] and r["handoff_ok"] for r in rows), "rows": rows}


# ---------- 3 ----------
def run_operations():
    db = fresh_db()
    guard = {"calls": 0, "fallbacks": 0}
    real_write = writer.write

    def counted(what, facts):
        guard["calls"] += 1
        out = real_write(what, facts)
        guard["fallbacks"] += out is None
        return out
    operations.writer.write = counted
    rows = []
    for path, late, quiet, ok in cases.OPERATIONS:
        s = make(db, path, late, quiet)
        why = "failed_attempt" if s.status == "failed_attempt" else "late" if shipments.is_late(s) else "stuck"
        try:
            d = operations.decide(operations.facts(s, why))
            got = d["action"] + (" (rule fallback)" if d["reason"].startswith("ما قدرنا نقرأ") else "")
            if got != "no_action":
                operations.customer_email(s, d)
        except Exception as exc:
            got = f"error: {exc}"[:60]
        rows.append({"status": s.status, "days_late": late, "hours_quiet": quiet, "accept": sorted(ok), "got": got,
                     "ok": got in ok, "fallback": "fallback" in got})
        print("ops", "ok " if got in ok else "XX ", s.status, late, quiet, got, flush=True)
    operations.writer.write = real_write
    return {"n": len(rows), "correct": sum(r["ok"] for r in rows), "fallbacks": sum(r["fallback"] for r in rows),
            "writer_calls": guard["calls"],
            "writer_fallbacks": guard["fallbacks"], "rows": rows}


# ---------- 4 ----------
def day_of(rule: str, today):
    from datetime import timedelta as td
    if not rule:
        return ""
    if rule == "tomorrow":
        return (today + td(days=1)).isoformat()
    if rule.startswith("+"):
        return (today + td(days=int(rule[1:]))).isoformat()
    wd = int(rule.split(":")[1])
    return next(today + td(days=i) for i in range(1, 8) if (today + td(days=i)).weekday() == wd).isoformat()


def run_requests():
    from wasel.models import PickupPoint
    from wasel.ui import local
    db = fresh_db()
    s = make(db, ["picked_up", "in_transit"], -1, 4, "الرياض", "جدة")
    db.add_all([PickupPoint(city="جدة", name="خزانة واصل، الروضة", area="حي الروضة، شارع صاري"),
                PickupPoint(city="جدة", name="نقطة استلام، الحمراء", area="حي الحمراء، طريق الكورنيش")])
    db.commit()
    points = {p.name.split("، ")[-1]: p.id for p in db.query(PickupPoint)}
    today = local(now()).date()
    rows = []
    for text, so_far, asked, want in cases.REQUESTS:
        draft = {k: (day_of(v, today) if k == "day" else v) for k, v in so_far.items()}
        history = ([{"role": "user", "content": "ابي اغير توصيل شحنتي"}, {"role": "assistant", "content": asked}] if asked else []) + \
            [{"role": "user", "content": text}]
        try:
            got = requests.understand(db, history, s, draft)
        except Exception as exc:
            got = {"error": str(exc)[:100]}
        bad = []
        for k, v in want.items():
            if k == "day":
                ok = got.get("day", "") == day_of(v, today)
            elif k == "address_has":
                ok = v.lower() in got.get("address", "").lower()
            elif k == "point":
                ok = got.get("point_id") == (points[v] if v else None)
            elif k == "confirm_not":
                ok = got.get("confirm") != v
            else:
                ok = got.get(k) == v
            if not ok:
                bad.append(k)
        rows.append({"text": text, "want": want, "got": {k: got.get(k) for k in ("action", "day", "slot", "address", "point_id",
                     "phone_last4", "confirm", "wants_human", "about_change", "error") if got.get(k) not in (None, "", False) or k == "about_change"},
                     "ok": not bad, "bad": bad})
        print("requests", "ok " if not bad else "XX ", text, bad, flush=True)
    return {"n": len(rows), "correct": sum(r["ok"] for r in rows), "rows": rows}


# ---------- 5 ----------
def run_feedback():
    rows = []
    for stars, comment, tag, follow in cases.FEEDBACK:
        try:
            r = feedback.review(stars, comment, {"late": tag == "late"})
        except Exception as exc:
            r = {"tag": f"ERROR {exc}"[:60], "follow_up": None, "summary": ""}
        tag_ok, follow_ok = r["tag"] == tag, follow is None or r["follow_up"] == follow
        rows.append({"stars": stars, "comment": comment, "want": tag, "got": r["tag"], "want_follow": follow,
                     "got_follow": r["follow_up"], "summary": r["summary"], "tag_ok": tag_ok, "follow_ok": follow_ok})
        print("feedback", "ok " if tag_ok and follow_ok else "XX ", stars, comment, r["tag"], r["follow_up"], flush=True)
    return {"n": len(rows), "tag_ok": sum(r["tag_ok"] for r in rows), "follow_ok": sum(r["follow_ok"] for r in rows),
            "follow_checked": sum(r["want_follow"] is not None for r in rows), "rows": rows}


# ---------- 6 ----------
def run_quotes():
    db = fresh_db()
    rows = []
    for q, total in cases.QUOTES:
        try:
            r = support.answer(db, [{"role": "user", "content": q}])
            text = r.text
        except Exception as exc:
            text = f"ERROR {exc}"
        ok = total in text
        rows.append({"q": q, "want": total, "answer": text, "ok": ok})
        print("quote", "ok " if ok else "XX ", q, "=>", text[:120].replace("\n", " "), flush=True)
    return {"n": len(rows), "correct": sum(r["ok"] for r in rows), "rows": rows}


def report(res: dict) -> str:
    lines = [f"# Evaluation results\n", f"Model: `{settings.llm_model}` (via {settings.llm_base_url.split('//')[1].split('/')[0]}). "
             f"Run on {now().strftime('%Y-%m-%d')}. The labels were written by me before the run, and the test sets are small.\n"]
    if "triage" in res:
        t = res["triage"]
        lines += ["## 1. Triage: does the chat go to a person when it should?\n",
                  f"- {t['n']} customer messages (Arabic dialect and English).",
                  f"- Handoff decision right: **{t['handoff_correct']}/{t['n']}**.",
                  f"- Needed a person but was not handed off: **{t['handoff_missed']}** of {t['handoff_needed']}.",
                  f"- Handed off without need: **{t['handoff_extra']}**.",
                  f"- Topic right (shipment, policy, person, other): {t['intent_correct']}/{t['n']}.\n"]
        bad = [r for r in t["rows"] if r["want_person"] != r["got_person"] or r["want"] != r["got"]]
        if bad:
            lines += ["| Message | Expected | Got |", "|---|---|---|"] + [
                f"| {r['text']} | {r['want']}, person={r['want_person']} | {r['got']}, person={r['got_person']} |" for r in bad]
            lines.append("")
    if "answers" in res:
        a = res["answers"]
        lines += ["## 2. Answers: are the facts right?\n",
                  f"- {a['n']} questions about four test shipments and the policies.",
                  f"- Every check passed (facts, language, handoff): **{a['all_ok']}/{a['n']}**.",
                  f"- Facts right: {a['facts_ok']}/{a['n']}. Language right: {a['lang_ok']}/{a['n']}. Handoff right: {a['handoff_ok']}/{a['n']}.\n"]
        bad = [r for r in a["rows"] if not (r["facts_ok"] and r["lang_ok"] and r["handoff_ok"])]
        if bad:
            lines += ["| Question | Reply | Failed |", "|---|---|---|"] + [
                f"| {r['q']} | {r['answer'][:160].replace(chr(10), ' ').replace('|', '/')} | "
                f"{', '.join(k for k in ('facts_ok', 'lang_ok', 'handoff_ok') if not r[k])} |" for r in bad]
            lines.append("")
    if "operations" in res:
        o = res["operations"]
        lines += ["## 3. Operations agent: right next step?\n",
                  f"- {o['n']} shipments (late, stuck, failed delivery).",
                  f"- Action I would accept: **{o['correct']}/{o['n']}** (the model's own choice; "
                  f"{o.get('fallbacks', 0)} answers could not be read and went to the rule-based fallback, counted as wrong).",
                  f"- Writer guard: {o['writer_fallbacks']} of {o['writer_calls']} drafted emails were replaced by the template "
                  f"(the model added a number that was not in the facts, or returned bad JSON).\n"]
        bad = [r for r in o["rows"] if not r["ok"]]
        if bad:
            lines += ["| Status | Days late | Hours without update | Accept | Got |", "|---|---|---|---|---|"] + [
                f"| {r['status']} | {r['days_late']} | {r['hours_quiet']} | {', '.join(r['accept'])} | {r['got']} |" for r in bad]
            lines.append("")
    if "requests" in res:
        r = res["requests"]
        lines += ["## 4. Requests agent: does it understand the change?\n",
                  f"- {r['n']} customer messages: new day and time in dialect (بكرة، بعد بكرة، الأحد العصر), new address, "
                  "pickup point, cancel, the 4 digits, yes or no, a different question, and one injection attempt.",
                  f"- Every checked field right: **{r['correct']}/{r['n']}**.",
                  "- Code checks every value after the model (open days, Friday, time slots, the phone digits, the yes), "
                  "so a wrong field leads to a question, not a wrong change. The safety rules are tested in `tests/test_options.py`.\n"]
        bad = [x for x in r["rows"] if not x["ok"]]
        if bad:
            lines += ["| Message | Expected | Got | Wrong field |", "|---|---|---|---|"] + [
                f"| {x['text']} | {json.dumps(x['want'], ensure_ascii=False)} | {json.dumps(x['got'], ensure_ascii=False)} | {', '.join(x['bad'])} |"
                for x in bad]
            lines.append("")
    if "feedback" in res:
        f = res["feedback"]
        lines += ["## 5. Feedback agent: right reason, and follow-up when needed?\n",
                  f"- {f['n']} reviews (1 to 5 stars, Arabic and English, one injection attempt).",
                  f"- Reason right: **{f['tag_ok']}/{f['n']}**.",
                  f"- Follow-up decision right: **{f['follow_ok'] - (f['n'] - f['follow_checked'])}/{f['follow_checked']}** "
                  f"(the other {f['n'] - f['follow_checked']} could go either way). 1 or 2 stars always get a follow-up, by code.\n"]
        bad = [x for x in f["rows"] if not (x["tag_ok"] and x["follow_ok"])]
        if bad:
            lines += ["| Stars | Review | Expected | Got |", "|---|---|---|---|"] + [
                f"| {x['stars']} | {x['comment'] or '(no comment)'} | {x['want']}, follow={x['want_follow']} | {x['got']}, follow={x['got_follow']} |"
                for x in bad]
            lines.append("")
    if "quotes" in res:
        q = res["quotes"]
        lines += ["## 6. Price questions it had not seen\n",
                  f"- {q['n']} new questions with a weight. The support agent now passes the cities and weight to a price function "
                  "instead of doing the sum itself.",
                  f"- Right total in the reply: **{q['correct']}/{q['n']}**.\n"]
        bad = [x for x in q["rows"] if not x["ok"]]
        if bad:
            lines += ["| Question | Expected | Reply |", "|---|---|---|"] + [
                f"| {x['q']} | {x['want']} | {x['answer'][:160].replace(chr(10), ' ').replace('|', '/')} |" for x in bad]
            lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    parts = sys.argv[1:] or ["triage", "answers", "operations"]
    path = OUT / "results.json"
    res = json.loads(path.read_text(encoding="utf-8")) if path.exists() and sys.argv[1:] else {}
    for part in parts:
        res[part] = {"triage": run_triage, "answers": run_answers, "operations": run_operations, "requests": run_requests,
                     "feedback": run_feedback, "quotes": run_quotes}[part]()
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "results.md").write_text(report(res), encoding="utf-8")
    print(report(res))
