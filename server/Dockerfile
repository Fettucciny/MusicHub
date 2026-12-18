# MusicHub server. /data: database, phone copies, artwork, account cookies. /music: the library.
FROM denoland/deno:bin-2.9.9 AS deno
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MUSICHUB_DATA_DIR=/data MUSICHUB_MUSIC_DIR=/music
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# yt-dlp solves YouTube's JavaScript challenges with Deno
COPY --from=deno /deno /usr/local/bin/deno
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY musichub_server ./musichub_server

# runs as Unraid's nobody:users (99:100), which owns appdata and the media share
RUN useradd --uid 99 --gid 100 --no-create-home --home-dir /tmp musichub 2>/dev/null || true; \
    mkdir -p /data /music && chown 99:100 /data /music
USER 99:100
ENV HOME=/tmp XDG_CACHE_HOME=/tmp/cache
VOLUME ["/data", "/music"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')"
CMD ["uvicorn", "musichub_server.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
