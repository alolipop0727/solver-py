FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    TS_HOST=0.0.0.0 \
    TS_HEADLESS=true \
    TS_BROWSER_CHANNEL=

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && python -m patchright install --with-deps chromium

COPY config.py solver.py server.py cli.py verify.py ./

EXPOSE 8191

CMD ["python", "server.py", "--host", "0.0.0.0", "--port", "8191"]
