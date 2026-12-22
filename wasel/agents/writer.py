"""The writer agent: short, friendly customer messages from facts it is given.

Guard: every number in the text must already be in the facts. If the model adds
a number (a date, a price, a count) that is not there, its text is thrown away
and the plain template is used instead.
"""
import json
import re

from ..config import settings
from . import llm

PROMPT = """أنت كاتب رسائل خدمة العملاء في {company}، شركة شحن سعودية.
اكتب {what} بلهجة سعودية بيضاء مهذبة وواضحة.
- من جملتين إلى أربع جمل، بدون تحية ختامية وبدون توقيع.
- استخدم الحقائق المعطاة فقط. لا تضف أي رقم أو تاريخ أو مكان أو وعد غير موجود فيها، ولا تقل إن الشحنة في الطريق إلا إذا where_now يقول كذا.
- اكتب بلهجة قريبة من العميل، مثل: «أهلًا لمى، نعتذر منك…»، وقل «شحنتك» مو «الطرد».
- لا تذكر أنك ذكاء اصطناعي.
أرجع JSON فقط: {{"subject": "عنوان قصير", "text": "نص الرسالة"}}"""

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", (text or "").translate(DIGITS)))


def invented_numbers(text: str, facts: dict) -> set[str]:
    return numbers(text) - numbers(json.dumps(facts, ensure_ascii=False))


def write(what: str, facts: dict) -> dict | None:
    """Returns {"subject", "text"} or None when the model is down or broke the guard."""
    try:
        msg = llm.chat([{"role": "system", "content": PROMPT.format(company=settings.company_name, what=what)},
                        {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
                       temperature=0.4, json_mode=True)
        data = json.loads(msg.content or "{}")
    except (llm.LLMUnavailable, json.JSONDecodeError):
        return None
    subject, text = str(data.get("subject", "")).strip(), str(data.get("text", "")).strip()
    if not subject or len(text) < 15 or invented_numbers(subject + " " + text, facts):
        return None
    return {"subject": subject[:120], "text": text[:1200]}


def draft_campaign(brief: str) -> dict | None:
    """A campaign email from a staff brief. Numbers must come from the brief."""
    return write("رسالة عرض تسويقية قصيرة للعملاء المشتركين في العروض، من وصف الموظف", {"brief": brief})
