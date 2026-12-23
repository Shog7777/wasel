# Wasel (واصل)

A shipment tracking platform with five AI agents. Customers track their shipment, choose how it is delivered (a new day and time, a new address, or a pickup point), book a new shipment with a live price, and chat with an assistant that answers from real data, makes delivery changes in the chat, and hands the chat to a person when it should. Staff manage shipments and deliveries, reply to customers, send emails, and approve what the operations agent suggests.

**Live demo:** [wasel-qyot.onrender.com](https://wasel-qyot.onrender.com). Sample data; press «جرّب لوحة الموظفين» on the staff login to see the dashboard. No real emails are sent. The first visit after a quiet spell takes about a minute while the free server wakes up.

**Demo video:** [docs/wasel-demo.mp4](docs/wasel-demo.mp4) (4:25, recorded on the live site): tracking, a price question, rescheduling with phone check, the delivery PIN, a new booking, staff approval, rating, the operations agent's suggestions, handoff to a person, and the email log.

It is a generic product, not built for one company: the company name, policies and email settings live in `.env` and `data/policies/`.

![Tracking page](docs/tracking.png)

## What it does

**For customers**
- Track a shipment by its number: current stage, route, expected date, and every stop on the way.
- Change the delivery from the tracking page or in the chat: a new day and time slot (no Fridays, Saturday from 2 pm), a new address in the same city, or collecting it from a pickup point (a locker or partner store). The customer proves the shipment is theirs with the last 4 digits of the receiver's phone.
- A 4-digit delivery code, sent in the email when the shipment goes out, shown on the tracking page after the check. The courier needs it to mark the shipment delivered.
- Send a shipment: a form with a live price (same rules as the policy), then staff accept it and both sides get the tracking number.
- Rate the delivery afterwards (1 to 5 stars and a comment).
- An email on every status change, with a link back to the tracking page.
- A support chat that answers in Arabic (Saudi dialect) or English, and a button to reach a person.

**For staff**
- Create shipments and move them through the stages. Moves that make no sense (created → delivered) are refused.
- Today's deliveries: the shipments with couriers or at pickup points, with address, time slot and cash to collect. Delivered needs the customer's code, or a written reason.
- Shipment requests from the public form: accept (creates the shipment, emails sender and receiver) or reject. A printable label for each shipment.
- Ratings, with the reason the feedback agent found and the ones that need a follow-up.
- A live inbox for chats the assistant handed over, with the shipment beside the chat.
- Marketing campaigns, sent only to customers who agreed, each with its own unsubscribe link.
- Suggestions from the operations agent, which staff approve, edit or reject.

## The agents

```mermaid
flowchart LR
  Q[Customer message] --> T[Triage agent<br/>JSON: topic, number, needs a person?]
  T --> C{Code}
  C -->|lookup| DB[(Shipments)]
  C -->|BM25| P[Policies]
  C -->|needs a person| H[Staff inbox]
  DB --> R[Reply agent]
  P --> R
  R --> A[Answer in the customer's language]
```

1. **Support: triage agent + reply agent.** The triage agent returns JSON: the topic, the tracking number and whether a person is needed. Code then looks up the shipment, searches the policies and moves the chat to the inbox. The reply agent writes the answer from those facts only.
   I first built one agent with tools. The small model sometimes said "I'll transfer you" without calling the tool, and sometimes sent a broken tool call. Splitting it means the handoff is a field that code checks, so the reply can't promise a transfer that did not happen.
2. **Operations agent.** Code finds shipments that need attention (late, no update for 48 hours, or a failed delivery). The agent picks one action from a fixed list (notify about a delay, set a new date, investigate, contact the customer) and says why. Nothing reaches a customer before a staff member approves.
3. **Requests agent.** When the triage agent sees a change request, the chat moves to this agent. It reads the conversation and fills a form (JSON): which change, the day from a list of open days (it turns «بكرة» or «الأحد العصر» into a date), the time slot, the address, the pickup point, the 4 digits, yes or no. Code checks every value: that the shipment can still change, that the day and slot are open, and that the digits match the receiver's phone (the model never sees the phone; five wrong tries lock it for an hour). Code asks for what is missing, repeats the change and applies it only after a clear yes. Cancelling, another city or another receiver goes to a person.
4. **Feedback agent.** Reads ratings of 3 stars or less and ratings with a comment, tags the reason (late, courier, damaged, wrong item, updates, praise) and decides if staff should follow up. 1 or 2 stars always get a follow-up, by code.
5. **Writer agent.** Drafts the customer emails for the operations agent, and campaign emails from a short brief. **Guard:** every number in its text must already be in the facts it was given. If it adds a date, price or count that is not there, its text is dropped and a plain template is used.

The support agent also gets a price function: when the customer gives the cities and the weight, code works out the total and the agent only says it.

The tracking page and the agents show the same public facts only: status, cities and dates. The customer's name, phone and email never go to the reply agent.

## Results

Measured on small test sets that I labelled before running them (`evaluation/cases.py`), with `gemini-3.5-flash-lite` on the free tier. Full tables are in [evaluation/results.md](evaluation/results.md).

| Test | Result |
|---|---|
| Triage: hand the chat to a person or not (36 messages, Arabic dialect and English, including a prompt injection) | **36/36**, none missed out of the 14 that needed a person |
| Answers: facts, language and handoff right (22 questions about test shipments and policies) | **22/22** (was 21/22) |
| Operations agent: an action I would accept (12 late, stuck or failed shipments) | **12/12** |
| Writer guard: drafts dropped for an invented number | 0 of 12 |
| Requests agent: every field of the change right (30 messages: dialect days and times, addresses, pickup points, cancel, digits, yes/no, an off-topic question, an injection) | **30/30** |
| Feedback agent: reason right / follow-up right (20 reviews) | **19/20** / **16/16** |
| Price questions it had not seen (6, with weights) | **6/6** |

What failed, and what I changed:
- **Answers, first version 21/22.** For an 8 kg shipment between cities the assistant gave the price rule but not the total, 34 SAR. I did not tune the prompt for that question. Later I added the price function (a feature the booking page needed anyway), and the answers went to 22/22. Because that question was already in the test set, I wrote 6 new price questions to check it, and all 6 were right.
- **Feedback 19/20.** «وصلت بس ناقصها قطعة» (a missing piece) I labelled damaged or missing; the agent called it a wrong item. Staff still got the follow-up.
- **Operations, first run 10/12.** Both misses were errors, not wrong choices: once the model returned broken JSON and once the provider answered 503. Now the agent asks again after broken JSON, falls back to the usual rule for that case if it still can't read the answer, and the client retries once when the provider is busy. The second run was 12/12 with no fallback used.
- I started with Groq (`openai/gpt-oss-20b`), but its free tier allows 100 requests a day, which the evaluation alone uses up. Both providers work through the same settings.

## Install and run

You need Python 3.10+ and a free API key from any OpenAI-compatible provider. I used Gemini (`gemini-3.5-flash-lite`, key from [aistudio.google.com](https://aistudio.google.com/apikey)); Groq works too, and `.env.example` has both.

```bash
git clone https://github.com/Shog7777/wasel.git
cd wasel
python -m venv .venv
.venv\Scripts\activate            # Windows
source .venv/bin/activate         # macOS / Linux
pip install -r requirements.txt

copy .env.example .env            # Windows
cp .env.example .env              # macOS / Linux
# open .env: set LLM_API_KEY, SECRET_KEY and ADMIN_PASSWORD

python -m wasel.seed              # demo data: 40 customers, 70 shipments, one staff account
python -m wasel                   # http://localhost:8800
```

Staff sign in at `/admin` with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from `.env`. Demo customers use `example.com` addresses, which never receive mail.

**Emails.** With `EMAIL_BACKEND=outbox` emails are only saved, and you can read them under "البريد المرسل" in the dashboard. To send real emails set `EMAIL_BACKEND=smtp` and the `SMTP_*` settings (a Gmail app password, or the SMTP of Resend or Brevo, which have free tiers).

**Tests and evaluation**

```bash
pytest                             # 84 tests, no API key needed (a stand-in model is used)
python -m evaluation.run triage answers operations requests feedback quotes   # against the real model (~180 calls)
```

## Settings (.env)

| Variable | Meaning |
|---|---|
| `COMPANY_NAME`, `SITE_URL` | shown on the site and used for links in emails |
| `SECRET_KEY` | signs the staff session cookie |
| `DATABASE_URL` | SQLite by default; a `postgres://` URL (Neon, Render...) for a real deployment |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | any OpenAI-compatible API |
| `AUTO_SCAN_MINUTES` | run the operations agent every N minutes (0 = only from the button) |
| `STATUS_EMAIL_WRITER` | 1 = the writer agent writes every status email (one model call per update) |
| `EMAIL_BACKEND`, `SMTP_*`, `EMAIL_FROM` | `outbox` saves emails, `smtp` sends them |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first staff account, made at start-up |
| `SEED_DEMO` | 1 = fill an empty database with sample shipments |
| `DEMO_MODE` | 1 = a "try the dashboard" button on the login page, and no real emails are sent |

On an `https://` `SITE_URL` the app refuses to start with the example `SECRET_KEY` or `ADMIN_PASSWORD`, and the session cookie is secure.

## Deploy (free)

`render.yaml` deploys the site on Render's free plan; the data lives in a free Postgres on [Neon](https://neon.tech). Set `DATABASE_URL`, `SITE_URL`, `LLM_API_KEY` and `ADMIN_PASSWORD` in Render. The live demo runs this way, with Gemini (`gemini-3.5-flash-lite`) as the model; it ran on Groq at first, until the 100-requests-a-day free limit ran out. A `Dockerfile` is included for other hosts. The free Render plan sleeps after 15 minutes without visitors, so the first visit after that takes about a minute.

## Screenshots

| Customer | Staff |
|---|---|
| ![Home](docs/home.png) | ![Dashboard](docs/dashboard.png) |
| ![Support chat](docs/chat.png) | ![Inbox](docs/inbox.png) |
| ![Phone](docs/mobile.png) | ![Agent suggestions](docs/agents.png) |
| ![Delivery options](docs/options.png) | ![Today's deliveries](docs/deliveries.png) |
| ![Send a shipment](docs/ship.png) | ![Ratings](docs/ratings.png) |

## Limits

- The test sets are small and I wrote the labels myself, so the numbers show the direction, not a benchmark.
- Policy search is word matching (BM25), because the policies are a few short pages. A large knowledge base would need embeddings.
- The free model tier has rate limits. Each chat message uses two model calls, so the chat allows 8 messages a minute from one address.
- One staff role. Couriers use the "today's deliveries" page; there is no separate courier app or live map.
- The requests agent replies in Arabic only (fixed sentences); English customers get English answers from the support agent but Arabic ones while changing a delivery.
- No SMS or WhatsApp: updates and the delivery code go by email.
- Payments are cash or card with the courier; there is no online payment.

## Project structure

```
wasel/
  web.py           pages and API
  models.py        tables
  shipments.py     shipment stages, the rules between them, proof of delivery
  options.py       delivery changes the customer can make, and their rules
  pricing.py       prices and delivery times
  emails.py        status emails, campaigns, unsubscribe
  chat.py          support chats: agent -> waiting -> staff -> closed
  agents/
    support.py     triage agent + reply agent
    requests.py    requests agent (delivery changes in the chat)
    feedback.py    feedback agent (ratings)
    operations.py  operations agent
    writer.py      writer agent and its number guard
    knowledge.py   BM25 search over data/policies
    llm.py         one OpenAI-compatible client
  templates/, static/
data/policies/     the company policies the assistant answers from
evaluation/        test cases and runner
tests/             pytest
```
