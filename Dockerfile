FROM python:3.11-slim

RUN apt-get update && apt-get install -y ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY assets/studio-app/ /app/

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 8000

# Apply versioned schema changes on the staging web service before accepting
# traffic. This Dockerfile is used by the feature-branch staging service;
# production remains on main and is not changed by this commit.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000}"]
