FROM python:3.12-slim

# Install system FFmpeg + basic fonts (for Vietnamese burn-in subtitles)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY frontend/ ./frontend/

# Create writable runtime directories (works with non-root user 1000 on Hugging Face Spaces)
RUN mkdir -p /app/projects /app/data && chmod -R 777 /app/projects /app/data

# Default port 7860 matches Hugging Face Spaces; Railway/Render override via $PORT automatically
ENV PORT=7860
EXPOSE 7860

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
