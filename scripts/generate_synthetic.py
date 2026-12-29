"""Generate a realistic synthetic email dataset as .eml files.

Two mailboxes are produced so the same data can later demonstrate multi-user
isolation:

* ``alex``   – Alex Rivera, product manager at Northwind Labs
* ``jordan`` – Jordan Blake, operations lead at Bluepeak Health

Both deliberately contain a *different* "Sarah" talking about a *different*
"Q4 budget", so a cross-user leak would be immediately visible.

Each mailbox has a few multi-email threads covering the assignment's example
queries (Q4 budget, API integration, marketing team, product launch), PDF and
DOCX attachments, and unrelated "noise" emails so retrieval has to work.

Usage:  python scripts/generate_synthetic.py [--out data/emails]
"""

from __future__ import annotations

import argparse
import io
import random
import shutil
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

TZ = timezone(timedelta(hours=-5))  # US Eastern (standard time)


# --------------------------------------------------------------- attachments


def make_pdf(title: str, lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=LETTER)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(72, 720, title)
    pdf.setFont("Helvetica", 11)
    y = 696
    for line in lines:
        if y < 72:
            pdf.showPage()
            pdf.setFont("Helvetica", 11)
            y = 720
        pdf.drawString(72, y, line)
        y -= 16
    pdf.save()
    return buf.getvalue()


def make_docx(title: str, paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    import docx

    document = docx.Document()
    document.add_heading(title, level=1)
    for p in paragraphs:
        document.add_paragraph(p)
    if table:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# --------------------------------------------------------------- mailbox: alex

ALEX = ("Alex Rivera", "alex.rivera@northwind.io")
SARAH = ("Sarah Chen", "sarah.chen@northwind.io")  # Finance Director
DEV = ("Dev Patel", "dev.patel@northwind.io")  # Engineering lead
LENA = ("Lena Okafor", "lena.okafor@payflow.com")  # partner engineer
PRIYA = ("Priya Nair", "priya.nair@northwind.io")  # Head of Marketing
MKT = ("Northwind Marketing", "marketing@northwind.io")  # team list
TOM = ("Tom Becker", "tom.becker@northwind.io")  # marketing manager
RACHEL = ("Rachel Kim", "rachel.kim@northwind.io")  # VP Product
MIKE = ("Mike Torres", "mike.torres@northwind.io")  # CFO
HR = ("Northwind People Team", "people@northwind.io")
IT = ("Northwind IT", "it-help@northwind.io")


def d(month: int, day: int, hour: int = 10, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=TZ)


ALEX_EMAILS: list[dict] = [
    # ---- Q4 budget thread (Sarah) ----
    dict(id="budget-1", thread="budget", frm=SARAH, to=[ALEX, DEV, PRIYA], date=d(9, 15, 9, 12),
         subject="Q4 budget planning kickoff",
         body="""Hi all,

It's that time again. Our total Q4 operating budget is $1.2M across Product, Engineering and Marketing.
Please send me your department requests by September 30. Include headcount, contractors, cloud/infra,
travel and any one-off spend over $10K with a short justification.

Reminder: Mike wants us flat on cloud costs versus Q3, so plan for efficiency work if you're growing usage.

Thanks,
Sarah Chen
Finance Director"""),
    dict(id="budget-2", thread="budget", frm=ALEX, to=[SARAH], date=d(9, 26, 16, 40),
         subject="Re: Q4 budget planning kickoff",
         body="""Hi Sarah,

Product's Q4 request is $340K:
- $210K for two contract designers for the Atlas 2.0 launch (Oct–Dec)
- $80K for user research and beta incentives
- $50K for the PayFlow API integration partner fees

Happy to walk through it. The designer contracts are the only item that can't slip.

Alex"""),
    dict(id="budget-3", thread="budget", frm=SARAH, to=[ALEX, DEV, PRIYA], cc=[MIKE], date=d(10, 2, 11, 5),
         subject="Re: Q4 budget planning kickoff - final allocations",
         body="""Hi everyone,

Mike and I have finalized the Q4 budget. Summary (details in the attached PDF):

- Product: $300K approved (vs $340K requested). The user research line is cut to $40K; designer contracts approved in full.
- Engineering: $490K. Headcount is frozen until January; cloud spend must come down 12% vs Q3.
- Marketing: $410K, including the Atlas 2.0 launch campaign.

Any spend over $10K still needs my sign-off. I'll do a mid-quarter review in November.

Sarah""",
         attachment=("Q4_Budget_Summary.pdf", PDF, "pdf", (
             "Northwind Labs - Q4 2026 Budget Summary (approved Oct 2)",
             ["Total Q4 operating budget: $1,200,000",
              "Product: $300,000 (requested $340,000)",
              "  - Contract designers (Atlas 2.0): $210,000",
              "  - User research & beta incentives: $40,000 (reduced from $80,000)",
              "  - PayFlow partner fees: $50,000",
              "Engineering: $490,000 - headcount frozen until January; cloud spend -12% vs Q3",
              "Marketing: $410,000 - includes $150,000 Atlas 2.0 launch campaign",
              "Approval rule: any single spend over $10,000 requires Finance Director sign-off."]))),
    dict(id="budget-4", thread="budget", frm=SARAH, to=[ALEX, DEV, PRIYA], date=d(11, 20, 14, 30),
         subject="Q4 budget mid-quarter review",
         body="""Hi all,

Mid-quarter check on the Q4 budget:

- We're 8% under on travel, nice work.
- AWS is running $23K over plan, mostly the staging environment for the API integration. Dev, can we
  shut down the old v2 sandbox cluster?
- Product is on track. Alex, please defer the second round of beta incentives to Q1 if you can.

Overall we're forecasting to land within 2% of the $1.2M target.

Sarah"""),
    dict(id="budget-5", thread="budget", frm=DEV, to=[SARAH], cc=[ALEX], date=d(11, 21, 9, 50),
         subject="Re: Q4 budget mid-quarter review",
         body="""Sarah - yes, I'll tear down the v2 sandbox cluster this week. That should save about $9K/month.

Dev"""),
    dict(id="fy27", thread=None, frm=MIKE, to=[ALEX, SARAH, RACHEL], date=d(12, 2, 8, 30),
         subject="FY27 planning timeline",
         body="""Team,

FY27 annual planning starts January 6. Each leader owns a one-page strategy plus a Q1 budget draft
due January 20. Sarah will send templates. Please don't start Q1 hiring conversations before then.

Mike"""),
    # ---- API integration project (PayFlow) ----
    dict(id="api-1", thread="api", frm=DEV, to=[ALEX, LENA], date=d(9, 22, 13, 0),
         subject="PayFlow API integration - kickoff notes",
         body="""Hi Alex, Lena,

Notes from today's kickoff for the PayFlow API integration project:

Scope:
1. OAuth 2.0 client-credentials auth against the PayFlow API
2. Payment intent creation + refunds
3. Webhooks for payment status (signed with HMAC-SHA256)
4. Sandbox testing, then production rollout

Owners: Dev (Northwind engineering), Lena (PayFlow partner engineering), Alex (product sign-off).
Target: staging complete by mid-November, production in early December.

Dev"""),
    dict(id="api-2", thread="api", frm=LENA, to=[DEV, ALEX], date=d(10, 9, 15, 20),
         subject="Re: PayFlow API integration - status update",
         body="""Hi Dev, Alex,

Status on our side:
- OAuth flow is working in sandbox.
- Webhook retries are failing because your endpoint returns 301 instead of 200 - please make sure the
  URL has the trailing slash.
- Reminder that the sandbox rate limit is 100 requests/second per client.

Lena Okafor
Partner Engineering, PayFlow"""),
    dict(id="api-3", thread="api", frm=LENA, to=[DEV, ALEX], date=d(10, 28, 10, 15),
         subject="Action needed: PayFlow sandbox v2 deprecation",
         body="""Hi both,

Heads up: PayFlow is deprecating the v2 sandbox on November 15. Your integration needs to move to the
v3 API before then. Main changes are the new idempotency-key header and the renamed refund endpoint
(/v3/refunds). I'd estimate 3-4 days of work.

Lena"""),
    dict(id="api-4", thread="api", frm=DEV, to=[ALEX, LENA], date=d(11, 14, 17, 45),
         subject="PayFlow API integration complete in staging",
         body="""Hi all,

The PayFlow integration is fully migrated to v3 and passing end-to-end tests in staging, one day ahead
of the v2 deprecation. Spec and test results are in the attached doc.

Remaining before production: load test at 80 req/s and a security review of webhook signature
verification.

Dev""",
         attachment=("API_Integration_Spec.docx", DOCX, "docx", (
             "PayFlow API Integration - Technical Spec",
             ["Authentication: OAuth 2.0 client credentials. Tokens cached for 55 minutes.",
              "Endpoints used: /v3/payment_intents, /v3/refunds, /v3/webhooks.",
              "Webhook security: HMAC-SHA256 signature in the PayFlow-Signature header, 5 minute tolerance.",
              "Idempotency: every POST sends an Idempotency-Key UUID.",
              "Test results: 412 of 412 end-to-end tests passing in staging."],
             [["Milestone", "Date", "Status"],
              ["Sandbox auth", "Oct 6", "Done"],
              ["v3 migration", "Nov 13", "Done"],
              ["Load test", "Dec 1", "Planned"],
              ["Production go-live", "Dec 9", "Planned"]]))),
    dict(id="api-5", thread="api", frm=DEV, to=[ALEX, LENA, RACHEL], date=d(12, 3, 11, 0),
         subject="Re: PayFlow API integration - production go-live Dec 9",
         body="""Load test passed (sustained 85 req/s, p99 latency 240 ms) and the security review signed off
on webhook verification. We're go for production on Tuesday December 9 at 10am ET, behind a feature
flag for 10% of customers first.

Dev"""),
    # ---- Marketing team ----
    dict(id="mkt-1", thread="mkt", frm=PRIYA, to=[ALEX, TOM], date=d(10, 5, 12, 0),
         subject="Atlas 2.0 launch campaign brief",
         body="""Hi Alex,

Attached thinking for the Atlas 2.0 launch campaign: a 6-week program starting early January with a
customer webinar, a launch blog post, a press release and paid LinkedIn. Budget is $150K of our $410K Q4
allocation. Can you get us the final feature list and 3 customer quotes by November 15?

Priya Nair
Head of Marketing"""),
    dict(id="mkt-2", thread=None, frm=MKT, to=[ALEX], date=d(11, 3, 9, 0),
         subject="Marketing update: October webinar results",
         body="""Hi team,

October webinar results: 642 registrations, 281 live attendees (44%), 37 sales-qualified leads.
Top question from attendees was about the PayFlow payments integration, so we'll feature it in the
launch messaging.

- Northwind Marketing"""),
    dict(id="mkt-3", thread=None, frm=TOM, to=[ALEX], date=d(11, 24, 15, 10),
         subject="Need screenshots for the launch landing page",
         body="""Hey Alex, could you send 4-5 high-res screenshots of the Atlas 2.0 dashboard by Friday? The
landing page goes to design review next week.

Thanks, Tom (Marketing)"""),
    dict(id="mkt-4", thread=None, frm=MKT, to=[ALEX, RACHEL], date=d(12, 4, 16, 0),
         subject="Marketing update: launch assets ready for review",
         body="""Hi all,

The Atlas 2.0 launch assets are ready for review: landing page, launch blog post draft, press release
and the customer webinar deck. Please leave comments by December 12. The press embargo lifts on
launch day, January 20.

- Northwind Marketing"""),
    # ---- Product launch ----
    dict(id="launch-1", thread="launch", frm=ALEX, to=[RACHEL, DEV, PRIYA], date=d(10, 12, 10, 30),
         subject="Atlas 2.0 product launch plan",
         body="""Hi all,

Proposed plan for the Atlas 2.0 product launch:
- Private beta with 25 customers: Oct 20 - Dec 5
- Feature freeze: December 12
- Launch date: January 13, 2027
Headline features: redesigned dashboard, PayFlow payments integration, and role-based access control.

Alex"""),
    dict(id="launch-2", thread="launch", frm=DEV, to=[ALEX, RACHEL], date=d(10, 30, 14, 0),
         subject="Re: Atlas 2.0 product launch plan - beta feedback",
         body="""First beta feedback from 18 of 25 customers: they love the new dashboard (NPS 52), but 6 reported
slow load times on accounts with 10K+ records. We're adding pagination; fix lands next sprint.

Dev"""),
    dict(id="launch-3", thread="launch", frm=RACHEL, to=[ALEX, DEV, PRIYA], date=d(11, 10, 9, 15),
         subject="Re: Atlas 2.0 product launch plan - new launch date",
         body="""Team,

Given the PayFlow v3 migration, I'm moving the Atlas 2.0 launch date from January 13 to January 20,
2027. Feature freeze moves to December 19. This gives engineering a buffer and lets marketing run the
webinar the same week.

Rachel Kim
VP Product"""),
    dict(id="launch-4", thread="launch", frm=ALEX, to=[RACHEL, DEV, PRIYA, TOM], date=d(11, 25, 17, 0),
         subject="Atlas 2.0 launch checklist",
         body="""Attached is the launch checklist with owners. Please flag anything that's at risk.

Alex""",
         attachment=("Launch_Checklist.pdf", PDF, "pdf", (
             "Atlas 2.0 Launch Checklist (launch date: January 20, 2027)",
             ["[Eng]  Pagination fix for large accounts - Dev - Dec 5",
              "[Eng]  PayFlow production rollout - Dev - Dec 9",
              "[Eng]  Feature freeze - Dev - Dec 19",
              "[Mkt]  Landing page + press release - Priya/Tom - Dec 12 review",
              "[Mkt]  Customer webinar - Priya - Jan 21",
              "[Prod] Release notes and help center articles - Alex - Jan 9",
              "[Prod] Go / no-go meeting - Rachel - Jan 15",
              "[Sales] Sales enablement training - Jan 14"]))),
    dict(id="launch-5", thread="launch", frm=RACHEL, to=[ALEX, DEV, PRIYA], date=d(12, 5, 13, 30),
         subject="Atlas 2.0 launch readiness review",
         body="""Readiness review summary: engineering is green (pagination fix shipped, PayFlow going live Dec 9),
marketing is green, support is yellow - help center articles are behind. Go/no-go meeting stays on
January 15. Alex, please own the support catch-up plan.

Rachel"""),
]

ALEX_NOISE = [
    (HR, "Open enrollment closes November 21", "Reminder: benefits open enrollment closes Friday November 21. Log in to the benefits portal to choose medical, dental and vision plans for 2027."),
    (IT, "Scheduled password reset", "For security, all Northwind accounts must rotate passwords by October 31. Use the SSO portal; do not reply to emails asking for your password."),
    (HR, "Holiday party - December 18", "Join us on December 18 at 6pm at the Harbor Loft for the end-of-year party. RSVP by December 10."),
    (("Jamie Ortiz", "jamie.ortiz@northwind.io"), "Lunch & learn: intro to SQL", "I'm running a lunch & learn on SQL basics next Thursday at noon in the big conference room. Pizza provided!"),
    (("Customer Success", "support@northwind.io"), "Escalation: Acme Corp login issues", "Acme Corp reports intermittent SSO login failures since yesterday. Engineering is investigating; status page updated."),
    (("Ben Liu", "ben.liu@northwind.io"), "1:1 notes", "Thanks for the 1:1. Action items: I'll draft the onboarding flow spec, you'll review the roadmap doc. Next 1:1 in two weeks."),
    (("Travel Desk", "travel@northwind.io"), "Your trip to SaaStr Europa is booked", "Flight and hotel for SaaStr Europa (Nov 12-14) are confirmed. Itinerary attached in the travel portal."),
    (("Recruiting", "jobs@northwind.io"), "Interview loop: Senior Designer candidate", "Please complete your scorecard for Maya Singh's design interview by end of day."),
    (("Office Manager", "office@northwind.io"), "Kitchen renovation next week", "The 4th floor kitchen will be closed Monday through Wednesday for renovation. Coffee is on 3."),
    (("Data Weekly", "newsletter@dataweekly.com"), "Data Weekly #212: vector databases in production", "This week: lessons from running vector search at scale, Postgres tips, and a new open-source embedding model."),
    (("Ben Liu", "ben.liu@northwind.io"), "Roadmap doc comments", "Left comments on the H1 roadmap - mostly about sequencing RBAC before the audit log work."),
    (IT, "New laptop pickup", "Your replacement laptop is ready for pickup at the IT desk, 2nd floor, between 9am and 5pm."),
]


# --------------------------------------------------------------- mailbox: jordan

JORDAN = ("Jordan Blake", "jordan.blake@bluepeakhealth.org")
SARAH_L = ("Sarah Lopez", "sarah.lopez@bluepeakhealth.org")  # a *different* Sarah
OMAR = ("Omar Haddad", "omar.haddad@bluepeakhealth.org")
CARE = ("Bluepeak Communications", "comms@bluepeakhealth.org")
VENDOR = ("Erin Walsh", "erin.walsh@medisupply.com")

JORDAN_EMAILS: list[dict] = [
    dict(id="budget-1", thread="budget", frm=SARAH_L, to=[JORDAN, OMAR], date=d(9, 18, 10, 0),
         subject="Q4 budget for clinical operations",
         body="""Hi Jordan, Omar,

Clinical operations' Q4 budget is $2.8M. The biggest line is the Riverside clinic expansion ($1.1M).
Please keep overtime under $150K this quarter - we were 30% over in Q3.

Sarah Lopez
Controller, Bluepeak Health"""),
    dict(id="budget-2", thread="budget", frm=SARAH_L, to=[JORDAN], date=d(11, 17, 15, 0),
         subject="Re: Q4 budget for clinical operations - overtime warning",
         body="""Jordan, overtime is already at $132K with six weeks left in the quarter. Can you move two
night-shift nurses from agency contracts to the internal float pool? That should save around $40K.

Sarah"""),
    dict(id="vendor-1", thread="vendor", frm=VENDOR, to=[JORDAN], date=d(10, 14, 11, 0),
         subject="MediSupply contract renewal",
         body="""Hi Jordan, your MediSupply contract renews on January 1. We're proposing a 4% price increase
on gloves and gowns, offset by free next-day delivery. Let me know if you'd like to schedule a call.

Erin Walsh, MediSupply"""),
    dict(id="audit-1", thread="audit", frm=OMAR, to=[JORDAN], date=d(11, 6, 9, 0),
         subject="Joint Commission audit prep",
         body="""Jordan, the Joint Commission survey window opens in February. Priority gaps: hand hygiene
compliance logs at Riverside and expired fire-drill records. I'll own the logs; can you own the drills?

Omar""",
         attachment=("Audit_Prep_Plan.pdf", PDF, "pdf", (
             "Joint Commission Audit Prep Plan",
             ["Hand hygiene compliance logs - Omar - Dec 15",
              "Fire drill records - Jordan - Dec 20",
              "Medication storage temperature logs - Pharmacy - Jan 10",
              "Mock survey - Quality team - Jan 24"]))),
    dict(id="comms-1", thread=None, frm=CARE, to=[JORDAN], date=d(12, 1, 8, 0),
         subject="Riverside clinic opening announcement",
         body="""The Riverside clinic opens to patients on January 12. Press release and patient letter drafts
are ready for review by department leads."""),
]

JORDAN_NOISE = [
    (("Bluepeak HR", "hr@bluepeakhealth.org"), "Flu shot clinic", "Free flu shots for staff in the cafeteria Tuesday and Wednesday, 7am-3pm."),
    (("Bluepeak IT", "it@bluepeakhealth.org"), "EHR downtime Sunday", "The EHR will be offline Sunday 2-4am for an upgrade. Use downtime procedures."),
    (OMAR, "Staffing grid for December", "Draft December staffing grid is in the shared drive. Night shifts are tight on the 24th and 31st."),
    (("Bluepeak HR", "hr@bluepeakhealth.org"), "Annual compliance training due", "Complete HIPAA and workplace safety modules by December 31."),
]


# --------------------------------------------------------------- writing


def _addr(person: tuple[str, str]) -> str:
    return f"{person[0]} <{person[1]}>"


def build_message(spec: dict, owner: str, domain: str, thread_roots: dict[str, str]) -> EmailMessage:
    msg = EmailMessage()
    msg_id = f"<{owner}-{spec['id']}@{domain}>"
    msg["Message-ID"] = msg_id
    msg["From"] = _addr(spec["frm"])
    msg["To"] = ", ".join(_addr(p) for p in spec["to"])
    if spec.get("cc"):
        msg["Cc"] = ", ".join(_addr(p) for p in spec["cc"])
    msg["Subject"] = spec["subject"]
    msg["Date"] = format_datetime(spec["date"])
    thread = spec.get("thread")
    if thread:
        root = thread_roots.setdefault(thread, msg_id)
        if root != msg_id:
            msg["In-Reply-To"] = root
            msg["References"] = root
    msg.set_content(spec["body"].strip() + "\n")

    if att := spec.get("attachment"):
        filename, ctype, kind, payload = att
        data = make_pdf(*payload) if kind == "pdf" else make_docx(*payload)
        maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return msg


def noise_specs(noise: list, owner_addr: tuple[str, str], rng: random.Random) -> list[dict]:
    specs = []
    for i, (frm, subject, body) in enumerate(noise):
        when = d(9, 10) + timedelta(days=rng.randint(0, 85), hours=rng.randint(0, 8))
        specs.append(dict(id=f"misc-{i}", thread=None, frm=frm, to=[owner_addr], date=when, subject=subject, body=body))
    return specs


def write_mailbox(out: Path, owner: str, domain: str, owner_addr, emails: list[dict], noise: list, seed: int) -> int:
    rng = random.Random(seed)
    folder = out / owner
    folder.mkdir(parents=True, exist_ok=True)
    specs = sorted(emails + noise_specs(noise, owner_addr, rng), key=lambda s: s["date"])
    roots: dict[str, str] = {}
    for n, spec in enumerate(specs, start=1):
        msg = build_message(spec, owner, domain, roots)
        (folder / f"{n:03d}-{spec['id']}.eml").write_bytes(bytes(msg))
    return len(specs)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "data" / "emails")
    args = parser.parse_args()
    if args.out.exists():
        shutil.rmtree(args.out)
    n_alex = write_mailbox(args.out, "alex", "northwind.io", ALEX, ALEX_EMAILS, ALEX_NOISE, seed=7)
    n_jordan = write_mailbox(args.out, "jordan", "bluepeakhealth.org", JORDAN, JORDAN_EMAILS, JORDAN_NOISE, seed=11)
    print(f"Wrote {n_alex} emails for alex and {n_jordan} for jordan to {args.out}")


if __name__ == "__main__":
    main()
