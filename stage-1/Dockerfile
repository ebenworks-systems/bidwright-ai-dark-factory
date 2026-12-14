FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/app/data

WORKDIR /app
COPY server.py ./
RUN mkdir -p /app/data

EXPOSE 8080
CMD ["python", "server.py"]
