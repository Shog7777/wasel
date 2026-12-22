"""Prices and delivery times, the same rules as data/policies/shipping.md and delivery.md."""
import math

BASE_SAME_CITY = 18
BASE_BETWEEN_CITIES = 25
BASE_WEIGHT = 5
EXTRA_PER_KG = 3
COD_FEE = 10
MAX_WEIGHT = 30
MAIN_CITIES = {"الرياض", "جدة", "الدمام"}
CITIES = ["الرياض", "جدة", "الدمام", "مكة المكرمة", "المدينة المنورة", "الخبر", "تبوك", "أبها", "حائل", "بريدة"]


class QuoteError(ValueError):
    pass


def days(origin: str, destination: str) -> tuple[int, int]:
    if origin == destination:
        return 1, 2
    if origin in MAIN_CITIES and destination in MAIN_CITIES:
        return 2, 3
    return 3, 5


def quote(origin: str, destination: str, weight_kg: float, cod: bool = False) -> dict:
    origin, destination = origin.strip(), destination.strip()
    if not origin or not destination:
        raise QuoteError("اختر مدينة الإرسال ومدينة الوصول.")
    if not 0 < weight_kg <= MAX_WEIGHT:
        raise QuoteError(f"الوزن لازم يكون أكبر من صفر وما يتعدى {MAX_WEIGHT} كجم.")
    same = origin == destination
    base = BASE_SAME_CITY if same else BASE_BETWEEN_CITIES
    extra_kg = max(0, math.ceil(weight_kg - BASE_WEIGHT - 1e-9))
    lines = [(f"الشحن {'داخل المدينة' if same else 'بين المدن'} حتى {BASE_WEIGHT} كجم", base)]
    if extra_kg:
        lines.append((f"{extra_kg} كجم إضافي × {EXTRA_PER_KG} ريال", extra_kg * EXTRA_PER_KG))
    if cod:
        lines.append(("الدفع عند الاستلام", COD_FEE))
    low, high = days(origin, destination)
    return {"from": origin, "to": destination, "weight_kg": weight_kg, "price": sum(v for _, v in lines),
            "lines": lines, "days": f"{low} إلى {high} أيام عمل", "days_range": (low, high)}
