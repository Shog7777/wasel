# Wasel (واصل)

A shipment tracking platform with three AI agents. Customers track their shipment and chat with an assistant that answers from real data and hands the chat to a person when it should. Staff manage shipments, reply to customers, send emails, and approve what the operations agent suggests.

It is a generic product, not built for one company: the company name, policies and email settings live in `.env` and `data/policies/`.

![Tracking page](docs/tracking.png)

## What it does

**For customers**
- Track a shipment by its number: current stage, route, expected date, and every stop on the way.
- An email on every status change, with a link back to the tracking page.
- A support chat that answers in Arabic (Saudi dialect) or English, and a button to reach a person.

**For staff**
- Create shipments and move them through the stages. Moves that make no sense (created → delivered) are refused.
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
3. **Writer agent.** Drafts the customer emails for the operations agent, and campaign emails from a short brief. **Guard:** every number in its text must already be in the facts it was given. If it adds a date, price or count that is not there, its text is dropped and a plain template is used.

The tracking page and the agents show the same public facts only: status, cities and dates. The customer's name, phone and email never go to the reply agent.

## Results

Measured on small test sets that I labelled before running them (`evaluation/cases.py`), with `gemini-3.5-flash-lite` on the free tier. Full tables are in [evaluation/results.md](evaluation/results.md).

| Test | Result |
|---|---|
| Triage: hand the chat to a person or not (36 messages, Arabic dialect and English, including a prompt injection) | **36/36**, none missed out of the 14 that needed a person |
| Answers: facts, language and handoff right (22 questions about test shipments and policies) | **21/22** |
| Operations agent: an action I would accept (12 late, stuck or failed shipments) | **12/12** |
| Writer guard: drafts dropped for an invented number | 0 of 12 |

What failed, and what I changed:
- **Answers 21/22.** For an 8 kg shipment between cities the assistant gave the price rule (25 SAR up to 5 kg, plus 3 SAR a kilo) but not the total, 34 SAR. I left it as it is, because tuning the prompt for a test question would make the number mean less.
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
pytest                             # 55 tests, no API key needed (a stand-in model is used)
python -m evaluation.run           # the three agent tests against the real model (~110 calls)
```

## Settings (.env)

| Variable | Meaning |
|---|---|
| `COMPANY_NAME`, `SITE_URL` | shown on the site and used for links in emails |
| `SECRET_KEY` | signs the staff session cookie |
| `DATABASE_URL` | SQLite by default |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | any OpenAI-compatible API |
| `AUTO_SCAN_MINUTES` | run the operations agent every N minutes (0 = only from the button) |
| `STATUS_EMAIL_WRITER` | 1 = the writer agent writes every status email (one model call per update) |
| `EMAIL_BACKEND`, `SMTP_*`, `EMAIL_FROM` | `outbox` saves emails, `smtp` sends them |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first staff account, made by the seed script |

## Screenshots

| Customer | Staff |
|---|---|
| ![Home](docs/home.png) | ![Dashboard](docs/dashboard.png) |
| ![Support chat](docs/chat.png) | ![Inbox](docs/inbox.png) |
| ![Phone](docs/mobile.png) | ![Agent suggestions](docs/agents.png) |

## Limits

- The test sets are small and I wrote the labels myself, so the numbers show the direction, not a benchmark.
- Policy search is word matching (BM25), because the policies are a few short pages. A large knowledge base would need embeddings.
- The free model tier has rate limits. Each chat message uses two model calls, so the chat allows 8 messages a minute from one address.
- The assistant reads prices from the policy but does not always do the sum (see Results).
- One staff role. There is no courier app: staff move shipments by hand in the dashboard.
- SQLite is fine for a demo. For real traffic use Postgres (`DATABASE_URL`).

## Project structure

```
wasel/
  web.py           pages and API
  models.py        tables
  shipments.py     shipment stages and the rules between them
  emails.py        status emails, campaigns, unsubscribe
  chat.py          support chats: agent -> waiting -> staff -> closed
  agents/
    support.py     triage agent + reply agent
    operations.py  operations agent
    writer.py      writer agent and its number guard
    knowledge.py   BM25 search over data/policies
    llm.py         one OpenAI-compatible client
  templates/, static/
data/policies/     the company policies the assistant answers from
evaluation/        test cases and runner
tests/             pytest
```
