FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends exiftool && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir flask pillow

COPY server.py .
COPY static/ static/

ENV PHOTOS_ROOT=/photos
ENV HOST=0.0.0.0
ENV PORT=8099

EXPOSE 8099

CMD ["python", "server.py"]
