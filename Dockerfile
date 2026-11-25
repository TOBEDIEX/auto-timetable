FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 TT_DATA_DIR=/srv/data
# libarchive: lets the upload accept .rar / .7z / .tar.gz (without it only .zip works)
RUN apt-get update && apt-get install -y --no-install-recommends libarchive13 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN mkdir -p /srv/data
EXPOSE 8000
# $PORT is set by most cloud hosts; default 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
