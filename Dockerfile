FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    API_DATA_DIR=/app/data \
    PORT=8000

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install '.[api]' \
    && groupadd --gid 10001 research \
    && useradd --uid 10001 --gid research --create-home research \
    && mkdir /app/data \
    && chown research:research /app/data

USER research
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/healthz',timeout=3)"
CMD ["sh", "-c", "exec uvicorn equity_research.api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
