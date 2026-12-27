"""Read-only deterministic aggregation service for Stage 2.14 Career Action Center.

Guarantees:
- Zero LLM calls, zero DB writes, zero migrations.
- Strict user ownership checks on every entity.
- User-local timezone calendar classification (`tz_offset_minutes`) with UTC ISO-8601 output.
- Never exposes raw resume text, candidate `answer_text`, or prompts.
- Clearly distinguishes persisted timeline events from inferred deterministic recommendations.
- Never mutates application statuses, deadlines, or `compat-v3.1` compatibility scores.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set


_ACTIVE_APP_STATUSES: Set[str] = {"draft", "queued", "processing", "requires_action", "submitted", "interview"}
_COMPLETED_JOB_STATUSES: Set[str] = {"submitted", "interview", "rejected"}
_ACTIONABLE_APP_STATUSES: Set[str] = {"draft", "queued", "processing", "requires_action"}

_SEVERITY_RANK: Dict[str, int] = {"high": 0, "medium": 1, "low": 2}
_BUCKET_RANK: Dict[str, int] = {"overdue": 0, "due_today": 1, "action_needed": 2, "upcoming": 3}

_EVENT_LABEL: Dict[str, str] = {
    "created": "Application draft created",
    "approved": "Application approved",
    "draft_saved": "Application updated",
    "interview_scheduled": "Interview scheduled",
    "interview_cleared": "Interview cleared",
    "follow_up_updated": "Follow-up updated",
    "follow_up_cleared": "Follow-up cleared",
}


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _classify_dt(
    raw_dt: Optional[datetime],
    now_utc: datetime,
    tz_offset_minutes: int,
) -> Optional[Dict[str, Any]]:
    dt = _to_utc(raw_dt)
    if dt is None:
        return None
    user_tz = timezone(timedelta(minutes=tz_offset_minutes))
    local_now_date = now_utc.astimezone(user_tz).date()
    local_dt_date = dt.astimezone(user_tz).date()
    delta_days = (local_dt_date - local_now_date).days

    if dt < now_utc:
        bucket = "overdue"
    elif local_dt_date == local_now_date:
        bucket = "due_today"
    else:
        bucket = "upcoming"

    return {
        "dt_utc": dt,
        "iso": dt.isoformat(),
        "bucket": bucket,
        "days_until": delta_days,
    }


def _pick_latest(*values: Optional[datetime]) -> Optional[datetime]:
    latest: Optional[datetime] = None
    for v in values:
        u = _to_utc(v)
        if u is not None and (latest is None or u > latest):
            latest = u
    return latest


def _event_title(event_type: str) -> str:
    if event_type in _EVENT_LABEL:
        return _EVENT_LABEL[event_type]
    if event_type.startswith("status_"):
        st = event_type[len("status_"):].replace("_", " ").title()
        return f"Status changed to {st}"
    return event_type.replace("_", " ").capitalize()


def build_action_center_summary(
    *,
    user_id: int,
    apps: Sequence[Any],
    jobs: Sequence[Any],
    sessions: Sequence[Any],
    days: int = 30,
    tz_offset_minutes: int = 0,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Build deterministic Career Action Center payload strictly scoped to `user_id`."""
    now = _to_utc(now_utc) or datetime.now(timezone.utc)
    tz_off = max(-840, min(840, int(tz_offset_minutes or 0)))
    horizon_utc = now + timedelta(days=days) if days > 0 else None

    owned_apps = [a for a in apps if getattr(a, "user_id", None) == user_id]
    owned_jobs = [j for j in jobs if getattr(j, "user_id", None) == user_id]
    owned_sessions = [s for s in sessions if getattr(s, "user_id", None) == user_id]

    # Map job_id and application_id -> latest matching interview session id
    latest_session_by_app: Dict[int, int] = {}
    latest_session_by_job: Dict[int, int] = {}
    for s in sorted(
        owned_sessions,
        key=lambda x: _to_utc(getattr(x, "created_at", None)) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    ):
        sid = int(s.id)
        aid = getattr(s, "application_id", None)
        jid = getattr(s, "job_id", None)
        if aid is not None and int(aid) not in latest_session_by_app:
            latest_session_by_app[int(aid)] = sid
        if jid is not None and int(jid) not in latest_session_by_job:
            latest_session_by_job[int(jid)] = sid

    completed_job_ids: Set[int] = {
        int(a.job_id)
        for a in owned_apps
        if getattr(a, "job_id", None) is not None and a.status in _COMPLETED_JOB_STATUSES
    }

    follow_ups: List[Dict[str, Any]] = []
    interviews: List[Dict[str, Any]] = []
    deadlines: List[Dict[str, Any]] = []
    priorities: List[Dict[str, Any]] = []
    recommendations: List[Dict[str, Any]] = []
    timeline: List[Dict[str, Any]] = []

    attention_app_ids: Set[int] = set()
    overdue_follow_ups = 0
    follow_ups_due_today = 0
    upcoming_interviews = 0
    overdue_deadlines = 0
    upcoming_deadlines = 0
    completed_app_actions = 0
    answered_interview_questions = 0

    for a in owned_apps:
        app_id = int(a.id)
        title = str(getattr(a, "title", None) or f"Application #{app_id}")
        company = str(getattr(a, "company", None) or "Workspace")
        status = str(getattr(a, "status", "draft") or "draft")
        app_url = f"/applications?tab=all&app_id={app_id}"

        events = [
            ev for ev in (getattr(a, "events", None) or [])
            if getattr(ev, "user_id", None) == user_id
        ]
        last_ev_dt = _pick_latest(*(getattr(ev, "created_at", None) for ev in events))
        last_activity = _pick_latest(
            last_ev_dt,
            getattr(a, "updated_at", None),
            getattr(a, "submitted_at", None),
            getattr(a, "created_at", None),
        )

        # Count factual completed application outcomes
        if status in ("submitted", "interview"):
            completed_app_actions += 1

        # Persisted application events for unified timeline (never expose notes text)
        for ev in events:
            ev_dt = _to_utc(getattr(ev, "created_at", None))
            if ev_dt is None:
                continue
            ev_type = str(getattr(ev, "event_type", "draft_saved") or "draft_saved")
            msg = str(getattr(ev, "message", None) or "").strip()
            timeline.append(
                {
                    "entry_type": "persisted_event",
                    "category": "application",
                    "event_type": ev_type,
                    "title": _event_title(ev_type),
                    "subtitle": f"{title} at {company}" + (f" · {msg}" if msg and ev_type != "draft_saved" else ""),
                    "timestamp": ev_dt.isoformat(),
                    "target_url": app_url,
                }
            )

        if status == "rejected":
            continue

        needs_explicit_action = status == "requires_action" or (
            status in ("draft", "queued", "failed")
            and getattr(a, "follow_up_at", None) is None
            and getattr(a, "interview_at", None) is None
        )
        if status == "requires_action":
            attention_app_ids.add(app_id)
            priorities.append(
                {
                    "id": f"app_action_{app_id}",
                    "kind": "requires_action",
                    "severity": "high",
                    "timing_bucket": "action_needed",
                    "title": title,
                    "company": company,
                    "status": status,
                    "due_at": last_activity.isoformat() if last_activity else None,
                    "target_url": f"/applications?tab=requires-action&app_id={app_id}",
                    "evidence": str(getattr(a, "requires_action_reason", None) or "Application marked requires_action"),
                }
            )

        # Follow-ups
        fu_info = _classify_dt(getattr(a, "follow_up_at", None), now, tz_off)
        if fu_info is not None:
            bucket = fu_info["bucket"]
            if bucket == "overdue":
                overdue_follow_ups += 1
                attention_app_ids.add(app_id)
            elif bucket == "due_today":
                follow_ups_due_today += 1
                attention_app_ids.add(app_id)

            follow_ups.append(
                {
                    "id": app_id,
                    "company": company,
                    "title": title,
                    "status": status,
                    "follow_up_at": fu_info["iso"],
                    "timing_bucket": bucket,
                    "days_until": fu_info["days_until"],
                    "notes": getattr(a, "notes", None),
                    "last_activity_at": last_activity.isoformat() if last_activity else None,
                    "target_url": app_url,
                }
            )

            if bucket in ("overdue", "due_today"):
                priorities.append(
                    {
                        "id": f"fu_{app_id}",
                        "kind": f"follow_up_{bucket}",
                        "severity": "high" if bucket == "overdue" else "medium",
                        "timing_bucket": bucket,
                        "title": title,
                        "company": company,
                        "status": status,
                        "due_at": fu_info["iso"],
                        "target_url": app_url,
                        "evidence": "Follow-up overdue" if bucket == "overdue" else "Follow-up due today",
                    }
                )
            if bucket == "overdue":
                recommendations.append(
                    {
                        "id": f"rec_fu_{app_id}",
                        "entry_type": "inferred_recommendation",
                        "kind": "complete_overdue_follow_up",
                        "priority": "high",
                        "title": f"Complete overdue follow-up for {title}",
                        "detail": f"Your scheduled follow-up with {company} is overdue. Update the date or record progress notes.",
                        "evidence": f"follow_up_at={fu_info['iso']} (status: {status})",
                        "target_url": app_url,
                    }
                )

        # Interviews
        iv_info = _classify_dt(getattr(a, "interview_at", None), now, tz_off)
        if iv_info is not None:
            bucket = iv_info["bucket"]
            in_horizon = bucket == "overdue" or horizon_utc is None or iv_info["dt_utc"] <= horizon_utc
            if bucket in ("due_today", "upcoming") and in_horizon:
                upcoming_interviews += 1

            jid = int(a.job_id) if getattr(a, "job_id", None) is not None else None
            matched_sid = latest_session_by_app.get(app_id) or (latest_session_by_job.get(jid) if jid is not None else None)
            if matched_sid is not None:
                prep_url = f"/interview-prep?session_id={matched_sid}"
            elif jid is not None:
                prep_url = f"/interview-prep?job_id={jid}&app_id={app_id}"
            else:
                prep_url = "/interview-prep"

            interviews.append(
                {
                    "id": app_id,
                    "job_id": jid,
                    "company": company,
                    "title": title,
                    "status": status,
                    "interview_at": iv_info["iso"],
                    "timing_bucket": bucket,
                    "days_until": iv_info["days_until"],
                    "has_prep_session": matched_sid is not None,
                    "prep_url": prep_url,
                    "readiness_url": "/interview-readiness",
                    "application_url": app_url,
                }
            )

            if bucket in ("due_today", "upcoming") and in_horizon:
                priorities.append(
                    {
                        "id": f"iv_{app_id}",
                        "kind": "upcoming_interview",
                        "severity": "high" if iv_info["days_until"] <= 2 else "medium",
                        "timing_bucket": bucket,
                        "title": title,
                        "company": company,
                        "status": status,
                        "due_at": iv_info["iso"],
                        "target_url": prep_url,
                        "evidence": f"Interview scheduled ({'today' if bucket == 'due_today' else f'in {iv_info['days_until']}d'})",
                    }
                )
                recommendations.append(
                    {
                        "id": f"rec_iv_{app_id}",
                        "entry_type": "inferred_recommendation",
                        "kind": "prepare_upcoming_interview",
                        "priority": "high" if iv_info["days_until"] <= 3 else "medium",
                        "title": f"Prepare for interview at {company}",
                        "detail": (
                            f"Continue your existing prep session for {title}."
                            if matched_sid is not None
                            else f"Start an Interview Prep session for {title} grounded in your verified resume evidence."
                        ),
                        "evidence": f"interview_at={iv_info['iso']} (prep session: {'yes' if matched_sid is not None else 'none'})",
                        "target_url": prep_url,
                    }
                )

        # Active applications with no explicit next action scheduled
        if needs_explicit_action and status != "requires_action":
            recommendations.append(
                {
                    "id": f"rec_next_{app_id}",
                    "entry_type": "inferred_recommendation",
                    "kind": "add_next_action",
                    "priority": "low",
                    "title": f"Set a follow-up or next step for {title}",
                    "detail": f"This {status} application at {company} has no follow-up or interview date scheduled.",
                    "evidence": f"status={status}, follow_up_at=none, interview_at=none",
                    "target_url": app_url,
                }
            )

    # Deadlines (non-completed jobs only)
    for j in owned_jobs:
        jid = int(j.id)
        if jid in completed_job_ids:
            continue
        dl_info = _classify_dt(getattr(j, "application_deadline", None), now, tz_off)
        if dl_info is None:
            continue
        bucket = dl_info["bucket"]
        in_horizon = bucket == "overdue" or horizon_utc is None or dl_info["dt_utc"] <= horizon_utc
        if bucket == "overdue":
            overdue_deadlines += 1
        elif in_horizon:
            upcoming_deadlines += 1

        title = str(getattr(j, "title", None) or getattr(j, "url", None) or f"Job #{jid}")
        company = str(getattr(j, "company", None) or "Workspace")
        ws_url = f"/job-workspace?job_id={jid}"

        deadlines.append(
            {
                "id": jid,
                "company": company,
                "title": title,
                "analysis_status": str(getattr(j, "analysis_status", None) or "pending"),
                "application_deadline": dl_info["iso"],
                "timing_bucket": bucket,
                "days_until": dl_info["days_until"],
                "workspace_url": ws_url,
            }
        )

        if bucket == "overdue" or (in_horizon and dl_info["days_until"] <= 7):
            priorities.append(
                {
                    "id": f"dl_{jid}",
                    "kind": f"deadline_{bucket}",
                    "severity": "high" if bucket == "overdue" or dl_info["days_until"] <= 2 else "medium",
                    "timing_bucket": bucket,
                    "title": title,
                    "company": company,
                    "status": str(getattr(j, "analysis_status", None) or "pending"),
                    "due_at": dl_info["iso"],
                    "target_url": ws_url,
                    "evidence": "Deadline overdue" if bucket == "overdue" else ("Deadline due today" if bucket == "due_today" else f"Deadline in {dl_info['days_until']}d"),
                }
            )
            recommendations.append(
                {
                    "id": f"rec_dl_{jid}",
                    "entry_type": "inferred_recommendation",
                    "kind": "review_job_deadline",
                    "priority": "high" if bucket == "overdue" or dl_info["days_until"] <= 2 else "medium",
                    "title": f"Review {title} before deadline",
                    "detail": (
                        f"The deadline for {company} has passed. Confirm whether to close or update the saved job."
                        if bucket == "overdue"
                        else f"Review saved job details and decide whether to apply before the deadline at {company}."
                    ),
                    "evidence": f"application_deadline={dl_info['iso']}",
                    "target_url": ws_url,
                }
            )

    # Interview Prep sessions & saved attempts for unified timeline + completed actions count
    # NEVER expose raw answer_text!
    for s in owned_sessions:
        sid = int(s.id)
        s_title = str(getattr(s, "title", None) or f"Session #{sid}")
        s_company = str(getattr(s, "company", None) or "Workspace")
        s_created = _to_utc(getattr(s, "created_at", None))
        if s_created is not None:
            timeline.append(
                {
                    "entry_type": "persisted_event",
                    "category": "interview_prep",
                    "event_type": "interview_prep_created",
                    "title": "Interview prep session created",
                    "subtitle": f"{s_title} at {s_company} ({getattr(s, 'provider', 'deterministic')})",
                    "timestamp": s_created.isoformat(),
                    "target_url": f"/interview-prep?session_id={sid}",
                }
            )
        for q in (getattr(s, "questions", None) or []):
            if getattr(q, "user_id", None) != user_id:
                continue
            q_cat = str(getattr(q, "category", "technical") or "technical").replace("_", " ")
            owned_attempts = [
                att for att in (getattr(q, "attempts", None) or [])
                if getattr(att, "user_id", None) == user_id
            ]
            if owned_attempts:
                answered_interview_questions += 1
            for att in owned_attempts:
                a_dt = _to_utc(getattr(att, "created_at", None))
                if a_dt is None:
                    continue
                fb_status = str(getattr(att, "feedback_status", "pending") or "pending")
                timeline.append(
                    {
                        "entry_type": "persisted_event",
                        "category": "interview_prep",
                        "event_type": "interview_attempt_saved",
                        "title": "Interview answer saved",
                        "subtitle": f"{s_title} · {q_cat} · Attempt #{int(getattr(att, 'attempt_number', 1))} (feedback: {fb_status})",
                        "timestamp": a_dt.isoformat(),
                        "target_url": f"/interview-prep?session_id={sid}",
                    }
                )

    follow_ups.sort(key=lambda x: x["follow_up_at"])
    interviews.sort(key=lambda x: x["interview_at"])
    deadlines.sort(key=lambda x: x["application_deadline"])
    priorities.sort(
        key=lambda x: (
            _BUCKET_RANK.get(x["timing_bucket"], 9),
            _SEVERITY_RANK.get(x["severity"], 9),
            x["due_at"] or "9999",
        )
    )
    recommendations.sort(key=lambda x: (_SEVERITY_RANK.get(x["priority"], 9), x["id"]))
    timeline.sort(key=lambda x: x["timestamp"], reverse=True)

    return {
        "days": days,
        "tz_offset_minutes": tz_off,
        "overview": {
            "applications_requiring_attention": len(attention_app_ids),
            "overdue_follow_ups": overdue_follow_ups,
            "follow_ups_due_today": follow_ups_due_today,
            "upcoming_interviews": upcoming_interviews,
            "overdue_deadlines": overdue_deadlines,
            "upcoming_deadlines": upcoming_deadlines,
            "completed_actions": completed_app_actions + answered_interview_questions,
            "completed_applications": completed_app_actions,
            "answered_interview_questions": answered_interview_questions,
        },
        "priorities": priorities[:20],
        "follow_ups": follow_ups,
        "interviews": interviews,
        "deadlines": deadlines,
        "recommendations": recommendations[:12],
        "timeline": timeline[:40],
    }
