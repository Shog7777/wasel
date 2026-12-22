FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY wasel ./wasel
COPY data/policies ./data/policies
RUN useradd --create-home app && mkdir -p /app/data && chown -R app /app/data
USER app
EXPOSE 8000
CMD uvicorn wasel.web:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips="*"
