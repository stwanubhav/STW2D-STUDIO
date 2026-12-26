# STW 2D Studio: FastAPI + Pillow/NumPy 2D Vector Animator + FFmpeg + Kokoro TTS client
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY studio studio
COPY web web

ENV STW_DATA=/data \
    STW_HOST=0.0.0.0 \
    STW_PORT=8765 \
    PYTHONUNBUFFERED=1

VOLUME /data
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4)"

CMD ["python", "main.py"]
