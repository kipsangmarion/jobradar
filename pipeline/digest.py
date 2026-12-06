"""Daily email digest: new matches + what changed in your applications."""
from __future__ import annotations

import html
import os
import smtplib
from email.message import EmailMessage

SOURCE_CREDIT = {"remoteok": "Remote OK", "remotive": "Remotive"}


def worth_sending(m: dict, min_fit: int) -> bool:
    """Above your threshold, or only held down because you haven't taken a test yet."""
    b = m["breakdown"]
    if m["fit"] >= min_fit:
        return True
    return bool(b.get("untested")) and not b.get("missing") and b.get("uncapped", 0) >= min_fit


def render(user: dict, matches: list[dict], events: list[dict], site_url: str) -> tuple[str, str]:
    e = html.escape
    n = len(matches)
    subject = f"JobRadar: {n} new match{'es' if n != 1 else ''}" + (f", {len(events)} application update{'s' if len(events) != 1 else ''}" if events else "")
    rows = []
    for m in matches:
        b = m["breakdown"]
        if b.get("untested") and m["fit"] < b.get("uncapped", 0):
            score = f"{m['fit']}% <span style='color:#a15c00'>(up to {b['uncapped']}% — take the {', '.join(b['untested'])} test)</span>"
        else:
            score = f"{m['fit']}%"
        credit = f" · via {SOURCE_CREDIT[m['source']]}" if m.get("source") in SOURCE_CREDIT else ""
        rows.append(
            f"<tr><td style='padding:10px 0;border-bottom:1px solid #eee'>"
            f"<a href='{e(m['url'])}' style='font-weight:600;color:#111'>{e(m['title'])}</a><br>"
            f"<span style='color:#555'>{e(m['company'])} · {e(b.get('location_reason',''))} · {e(b.get('employment_type','').replace('_',' '))}{credit}</span></td>"
            f"<td style='text-align:right;white-space:nowrap;padding-left:12px'>{score}</td></tr>")
    ev = "".join(
        f"<li>{e(x['company'])} — {e(x['title'])}: {e(x.get('from_stage') or '')} → <b>{e(x['to_stage'])}</b>"
        f"{' (from Gmail)' if x.get('source') == 'gmail' else ''}</li>" for x in events)
    body = (
        f"<div style='font-family:system-ui,sans-serif;max-width:640px'>"
        f"<p>Hi {e(user.get('display_name') or user['email'].split('@')[0])},</p>"
        + (f"<h3>New matches</h3><table style='width:100%;border-collapse:collapse'>{''.join(rows)}</table>" if rows else "")
        + (f"<h3>Application updates</h3><ul>{ev}</ul>" if ev else "")
        + f"<p><a href='{e(site_url)}'>Open JobRadar</a></p></div>")
    return subject, body


def send(to: str, subject: str, body_html: str) -> None:
    msg = EmailMessage()
    msg["From"] = os.environ.get("DIGEST_FROM") or os.environ["SMTP_USER"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content("Your email client needs HTML to show this digest.")
    msg.add_alternative(body_html, subtype="html")
    with smtplib.SMTP(os.environ.get("SMTP_HOST", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "587"))) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        s.send_message(msg)
