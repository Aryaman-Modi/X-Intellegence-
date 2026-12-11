FROM python:3.12-slim

# WeasyPrint needs Pango (HarfBuzz shaping); fonts-noto-core includes Noto Sans Devanagari for Hindi.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libfontconfig1 fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "weasyprint>=62"
COPY xintel ./xintel
COPY config ./config

ENV PYTHONUNBUFFERED=1 XINTEL_DATA_DIR=/tmp/xintel
EXPOSE 8000
CMD ["sh", "-c", "uvicorn xintel.web.app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
