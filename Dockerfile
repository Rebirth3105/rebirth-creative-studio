FROM python:3.11-slim

RUN apt-get update && apt-get install -y ffmpeg unzip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /source

COPY rebirth-creative-studio-v2.zip /tmp/project.zip

RUN unzip -q /tmp/project.zip -d /source

WORKDIR /source/assets/studio-app

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 8000

CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000}"]
