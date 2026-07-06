FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# Bundle PDF.js's core engine locally (from unpkg, a stable versioned CDN)
# at build time, so runtime never depends on an external CDN. We use our
# own minimal viewer (app/static/pdfjs/viewer.html + viewer.js) rather than
# Mozilla's prebuilt "web/" bundle, since the GitHub release zip's asset
# naming has changed across versions and wasn't reliable to pin here.
RUN mkdir -p /app/app/static/pdfjs \
    && curl -fL -o /app/app/static/pdfjs/pdf.min.js https://unpkg.com/pdfjs-dist@3.11.174/build/pdf.min.js \
    && curl -fL -o /app/app/static/pdfjs/pdf.worker.min.js https://unpkg.com/pdfjs-dist@3.11.174/build/pdf.worker.min.js

ENV PYTHONUNBUFFERED=1
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
