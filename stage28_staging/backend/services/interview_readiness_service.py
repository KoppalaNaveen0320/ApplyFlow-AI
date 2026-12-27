"""Read-only aggregation service for Stage 2.13 Interview Readiness Dashboard.

Strictly derives all metrics from persisted user-owned interview records:
- Zero LLM calls, zero database writes, zero duplication of interview_prep_service.
- Never exposes raw `answer_text`, prompts, or sensitive resume prose.
- Never computes fabricated numerical readiness or hiring scores.
- Never treats missing/unavailable/pending feedback as poor performance.
- Never promotes review-required resume skills or modifies `compat-v3.1` scores.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from services.interview_prep_service import FEEDBACK_DISCLAIMER, VALID_CATEGORIES

_CATEGORY_DISPLAY: Dict[str, str] = {
    "technical": "Technical",
    "behavioral": "Behavioral",
    "situational": "Situational",
    "skill_gap": "Skill gap",
    "resume_evidence": "Resume evidence",
}


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _date_key(dt: Optional[datetime]) -> Optional[str]:
    u = _to_utc(dt)
    return u.strftime("%Y-%m-%d") if u is not None else None


def _norm_phrase(raw: Any) -> Tuple[str, str]:
    """Return (lowercase_key, clean_display_text) or ('', '') for blank entries."""
    txt = " ".join(str(raw or "").strip().split())
    if not txt:
        return "", ""
    return txt.lower(), txt[:160]


def _pick_latest(*values: Optional[datetime]) -> Optional[datetime]:
    latest: Optional[datetime] = None
    for v in values:
        u = _to_utc(v)
        if u is not None and (latest is None or u > latest):
            latest = u
    return latest


def _top_concepts(
    bucket: Dict[str, Dict[str, Any]],
    *,
    limit: int,
    include_categories: bool = False,
) -> List[Dict[str, Any]]:
    ranked = sorted(
        bucket.values(),
        key=lambda item: (-int(item["count"]), str(item["label"]).lower()),
    )[:limit]
    out: List[Dict[str, Any]] = []
    for item in ranked:
        entry: Dict[str, Any] = {
            "concept": str(item["label"]),
            "count": int(item["count"]),
        }
        if include_categories:
            entry["categories"] = sorted(item["categories"])
        out.append(entry)
    return out


def build_interview_readiness_summary(
    *,
    user_id: int,
    sessions: Sequence[Any],
    owned_job_ids: Set[int],
    owned_app_ids: Set[int],
) -> Dict[str, Any]:
    """Aggregate read-only interview readiness data strictly scoped to `user_id`."""
    total_sessions = 0
    total_questions = 0
    questions_answered = 0
    total_attempts = 0
    attempts_with_feedback = 0
    attempts_without_feedback = 0
    latest_activity: Optional[datetime] = None

    daily_map: Dict[str, Dict[str, int]] = defaultdict(
        lambda: {"sessions_created": 0, "attempts_saved": 0, "feedback_generated": 0}
    )

    cat_stats: Dict[str, Dict[str, Any]] = {
        cat: {
            "category": cat,
            "total_questions": 0,
            "answered_questions": 0,
            "unanswered_questions": 0,
            "feedback_available_questions": 0,
            "feedback_missing_questions": 0,
            "ollama_questions": 0,
            "deterministic_questions": 0,
            "_concepts": {},
            "_first_unanswered_session_id": None,
            "_first_missing_fb_session_id": None,
        }
        for cat in VALID_CATEGORIES
    }

    global_concepts: Dict[str, Dict[str, Any]] = {}
    global_suggestions: Dict[str, Dict[str, Any]] = {}
    missing_req_sessions: Dict[str, Set[int]] = defaultdict(set)
    review_req_sessions: Dict[str, Set[int]] = defaultdict(set)
    display_missing_req: Dict[str, str] = {}
    display_review_req: Dict[str, str] = {}

    session_rows: List[Dict[str, Any]] = []
    first_incomplete_session_id: Optional[int] = None

    for sess in sessions:
        if getattr(sess, "user_id", None) != user_id:
            continue
        total_sessions += 1
        sess_id = int(sess.id)
        sess_created = _to_utc(getattr(sess, "created_at", None))
        sess_updated = _to_utc(getattr(sess, "updated_at", None))
        sess_latest = _pick_latest(sess_created, sess_updated)
        latest_activity = _pick_latest(latest_activity, sess_latest)

        cd = _date_key(sess_created)
        if cd:
            daily_map[cd]["sessions_created"] += 1

        # Skill gap context strictly from saved snapshot (never promoted!)
        snap = sess.skill_gap_snapshot if isinstance(getattr(sess, "skill_gap_snapshot", None), dict) else {}
        for raw_sk in (snap.get("missing_required_skills") or []):
            k, lbl = _norm_phrase(raw_sk)
            if k:
                missing_req_sessions[k].add(sess_id)
                display_missing_req.setdefault(k, lbl)
        for raw_rev in (snap.get("review_required_skills") or []):
            k, lbl = _norm_phrase(raw_rev)
            if k:
                review_req_sessions[k].add(sess_id)
                display_review_req.setdefault(k, lbl)

        sess_q_count = 0
        sess_answered = 0
        sess_attempts_count = 0
        sess_fb_count = 0

        for q in (getattr(sess, "questions", None) or []):
            if getattr(q, "user_id", None) != user_id:
                continue
            cat = str(getattr(q, "category", "") or "").strip()
            if cat not in cat_stats:
                continue

            total_questions += 1
            sess_q_count += 1
            st = cat_stats[cat]
            st["total_questions"] += 1

            q_src = str(getattr(q, "source", None) or ("ollama" if sess.provider == "ollama" else "deterministic"))
            if q_src == "ollama":
                st["ollama_questions"] += 1
            else:
                st["deterministic_questions"] += 1

            owned_attempts = [
                a for a in (getattr(q, "attempts", None) or [])
                if getattr(a, "user_id", None) == user_id
            ]
            has_answer = len(owned_attempts) > 0
            q_has_generated_fb = False

            if has_answer:
                questions_answered += 1
                sess_answered += 1
                st["answered_questions"] += 1
            else:
                st["unanswered_questions"] += 1
                if st["_first_unanswered_session_id"] is None:
                    st["_first_unanswered_session_id"] = sess_id
                if first_incomplete_session_id is None:
                    first_incomplete_session_id = sess_id

            for att in owned_attempts:
                total_attempts += 1
                sess_attempts_count += 1
                att_created = _to_utc(getattr(att, "created_at", None))
                att_updated = _to_utc(getattr(att, "updated_at", None))
                sess_latest = _pick_latest(sess_latest, att_created, att_updated)
                latest_activity = _pick_latest(latest_activity, att_created, att_updated)

                ad = _date_key(att_created)
                if ad:
                    daily_map[ad]["attempts_saved"] += 1

                fb_status = str(getattr(att, "feedback_status", "") or "")
                fb_obj = getattr(att, "feedback", None)
                if fb_status == "generated" and isinstance(fb_obj, dict):
                    attempts_with_feedback += 1
                    q_has_generated_fb = True
                    fbd = _date_key(att_updated or att_created)
                    if fbd:
                        daily_map[fbd]["feedback_generated"] += 1

                    seen_concepts_this_att: Set[str] = set()
                    for raw_mc in (fb_obj.get("missing_concepts") or []):
                        ck, clbl = _norm_phrase(raw_mc)
                        if not ck or ck in seen_concepts_this_att:
                            continue
                        seen_concepts_this_att.add(ck)
                        c_entry = st["_concepts"].setdefault(ck, {"label": clbl, "count": 0})
                        c_entry["count"] += 1
                        g_entry = global_concepts.setdefault(
                            ck, {"label": clbl, "count": 0, "categories": set()}
                        )
                        g_entry["count"] += 1
                        g_entry["categories"].add(cat)

                    seen_sugg_this_att: Set[str] = set()
                    for raw_sg in (fb_obj.get("suggestions") or []):
                        sk, slbl = _norm_phrase(raw_sg)
                        if not sk or sk in seen_sugg_this_att:
                            continue
                        seen_sugg_this_att.add(sk)
                        sg_entry = global_suggestions.setdefault(
                            sk, {"label": slbl, "count": 0, "categories": set()}
                        )
                        sg_entry["count"] += 1
                        sg_entry["categories"].add(cat)
                else:
                    # Pending / unavailable / timeout / disabled / invalid_output
                    # Counted factually — NEVER treated as weak performance.
                    attempts_without_feedback += 1

            if q_has_generated_fb:
                st["feedback_available_questions"] += 1
                sess_fb_count += 1
            elif has_answer:
                st["feedback_missing_questions"] += 1
                if st["_first_missing_fb_session_id"] is None:
                    st["_first_missing_fb_session_id"] = sess_id

        job_id = getattr(sess, "job_id", None)
        app_id = getattr(sess, "application_id", None)
        job_exists = job_id is not None and int(job_id) in owned_job_ids
        app_exists = app_id is not None and int(app_id) in owned_app_ids

        session_rows.append(
            {
                "id": sess_id,
                "title": str(getattr(sess, "title", "") or f"Session #{sess_id}"),
                "company": getattr(sess, "company", None),
                "job_id": int(job_id) if job_id is not None else None,
                "application_id": int(app_id) if app_id is not None else None,
                "provider": str(getattr(sess, "provider", "deterministic")),
                "generation_status": str(getattr(sess, "generation_status", "pending")),
                "question_count": sess_q_count,
                "answered_count": sess_answered,
                "attempts_count": sess_attempts_count,
                "feedback_count": sess_fb_count,
                "latest_activity_at": sess_latest,
                "created_at": sess_created,
                "job_exists": job_exists,
                "application_exists": app_exists,
                "prep_url": f"/interview-prep?session_id={sess_id}",
                "job_url": f"/ai-job-intelligence?job_id={int(job_id)}" if job_exists else None,
                "application_url": "/applications" if app_exists else None,
            }
        )

    session_rows.sort(
        key=lambda r: (r["latest_activity_at"] or r["created_at"] or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )

    categories_out: List[Dict[str, Any]] = []
    for cat in VALID_CATEGORIES:
        st = cat_stats[cat]
        categories_out.append(
            {
                "category": cat,
                "label": _CATEGORY_DISPLAY[cat],
                "total_questions": st["total_questions"],
                "answered_questions": st["answered_questions"],
                "unanswered_questions": st["unanswered_questions"],
                "feedback_available_questions": st["feedback_available_questions"],
                "feedback_missing_questions": st["feedback_missing_questions"],
                "ollama_questions": st["ollama_questions"],
                "deterministic_questions": st["deterministic_questions"],
                "recurring_missing_concepts": _top_concepts(st["_concepts"], limit=5),
            }
        )

    recurring_concepts = _top_concepts(global_concepts, limit=10, include_categories=True)
    recurring_suggestions = [
        {
            "suggestion": str(item["label"]),
            "count": int(item["count"]),
            "categories": sorted(item["categories"]),
        }
        for item in sorted(
            global_suggestions.values(),
            key=lambda x: (-int(x["count"]), str(x["label"]).lower()),
        )[:8]
    ]

    missing_req_out = [
        {"skill": display_missing_req[k], "session_count": len(sids)}
        for k, sids in sorted(
            missing_req_sessions.items(),
            key=lambda kv: (-len(kv[1]), display_missing_req[kv[0]].lower()),
        )[:10]
    ]
    review_req_out = [
        {"skill": display_review_req[k], "session_count": len(sids)}
        for k, sids in sorted(
            review_req_sessions.items(),
            key=lambda kv: (-len(kv[1]), display_review_req[kv[0]].lower()),
        )[:10]
    ]

    # Traceable practice recommendations (strictly derived from persisted records)
    recommendations: List[Dict[str, str]] = []
    if total_sessions == 0:
        recommendations.append(
            {
                "id": "start_first_session",
                "kind": "onboarding",
                "priority": "high",
                "title": "Start your first interview preparation session",
                "detail": "Pick a saved job in Interview Prep to generate questions across all five categories grounded in verified resume evidence.",
                "target_url": "/interview-prep",
                "evidence": "0 saved sessions",
            }
        )
    else:
        for cat in VALID_CATEGORIES:
            st = cat_stats[cat]
            if st["unanswered_questions"] > 0:
                sid = st["_first_unanswered_session_id"] or first_incomplete_session_id
                lbl = _CATEGORY_DISPLAY[cat]
                recommendations.append(
                    {
                        "id": f"unanswered_{cat}",
                        "kind": "unanswered_category",
                        "priority": "high" if cat in ("technical", "skill_gap", "resume_evidence") else "medium",
                        "title": f"Practise unanswered {lbl.lower()} questions",
                        "detail": f"You have {st['unanswered_questions']} unanswered {lbl.lower()} question(s) across your saved sessions.",
                        "target_url": f"/interview-prep?session_id={sid}" if sid else "/interview-prep",
                        "evidence": f"{st['answered_questions']}/{st['total_questions']} {lbl.lower()} answered",
                    }
                )

        if attempts_with_feedback > 0 and recurring_concepts:
            top = recurring_concepts[0]
            recommendations.append(
                {
                    "id": "review_recurring_concept",
                    "kind": "recurring_concept",
                    "priority": "high",
                    "title": f"Review recurring concept: {top['concept']}",
                    "detail": (
                        f"Mentioned as missing in {top['count']} saved feedback evaluation(s) across "
                        f"{', '.join(_CATEGORY_DISPLAY.get(c, c) for c in top['categories'])}. Qualitative guidance only."
                    ),
                    "target_url": "/interview-prep",
                    "evidence": f"Seen in {top['count']} generated feedback record(s)",
                }
            )
        elif questions_answered > 0 and attempts_with_feedback == 0:
            recommendations.append(
                {
                    "id": "generate_missing_feedback",
                    "kind": "missing_feedback",
                    "priority": "medium",
                    "title": "Request qualitative feedback on saved answers",
                    "detail": (
                        "You have saved practice answers without generated AI feedback yet. "
                        "Missing feedback is neutral and not counted as weak performance."
                    ),
                    "target_url": f"/interview-prep?session_id={session_rows[0]['id']}" if session_rows else "/interview-prep",
                    "evidence": f"{attempts_without_feedback} saved attempt(s) without feedback",
                }
            )
        else:
            missing_fb_total = sum(cat_stats[c]["feedback_missing_questions"] for c in VALID_CATEGORIES)
            if missing_fb_total > 0:
                target_sid = next(
                    (cat_stats[c]["_first_missing_fb_session_id"] for c in VALID_CATEGORIES if cat_stats[c]["_first_missing_fb_session_id"]),
                    None,
                )
                recommendations.append(
                    {
                        "id": "retry_pending_feedback",
                        "kind": "missing_feedback",
                        "priority": "low",
                        "title": "Generate feedback for remaining answered questions",
                        "detail": (
                            f"{missing_fb_total} answered question(s) do not have generated feedback yet. "
                            "Missing feedback does not indicate poor performance."
                        ),
                        "target_url": f"/interview-prep?session_id={target_sid}" if target_sid else "/interview-prep",
                        "evidence": f"{missing_fb_total} answered question(s) pending feedback",
                    }
                )

    progress_over_time = [
        {
            "date": day,
            "sessions_created": vals["sessions_created"],
            "attempts_saved": vals["attempts_saved"],
            "feedback_generated": vals["feedback_generated"],
        }
        for day, vals in sorted(daily_map.items())
    ]

    return {
        "overview": {
            "total_sessions": total_sessions,
            "total_questions": total_questions,
            "questions_answered": questions_answered,
            "questions_remaining": max(0, total_questions - questions_answered),
            "total_attempts": total_attempts,
            "attempts_with_feedback": attempts_with_feedback,
            "attempts_without_feedback": attempts_without_feedback,
            "latest_activity_at": latest_activity,
        },
        "progress_over_time": progress_over_time,
        "categories": categories_out,
        "weak_areas": {
            "has_feedback": attempts_with_feedback > 0,
            "disclaimer": FEEDBACK_DISCLAIMER,
            "recurring_missing_concepts": recurring_concepts,
            "recurring_suggestions": recurring_suggestions,
            "skill_gap_context": {
                "missing_required_skills": missing_req_out,
                "review_required_skills": review_req_out,
            },
        },
        "recommendations": recommendations[:8],
        "sessions": session_rows,
    }
