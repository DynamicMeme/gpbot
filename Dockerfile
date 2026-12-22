FROM python:3.12-slim

# ffmpeg: voice audio. libatomic1: Playwright's bundled Node (flyer scrapers) needs it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY . .

RUN mkdir -p /app/data /app/audio_files

VOLUME ["/app/data", "/app/audio_files"]

CMD ["python", "bot.py"]
