FROM python:3.13-slim

LABEL org.opencontainers.image.source=https://github.com/sidbhaumik/schema-compass-ai \
      org.opencontainers.image.licenses=MIT

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SCHEMA_COMPASS_HOME=/data HOST=0.0.0.0 PORT=8000 \
    SCHEMA_COMPASS_AUTH=local SCHEMA_COMPASS_CONTAINER=1

WORKDIR /app
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
COPY schema_compass ./schema_compass
COPY samples ./samples

RUN useradd --create-home --uid 10001 compass && mkdir -p /data && chown compass /data
USER compass
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz')"

# Single-user by default: publish the port on localhost only (-p 127.0.0.1:8000:8000).
# For teams, set SCHEMA_COMPASS_AUTH=proxy behind your sign-in proxy (see README).
# Set ANTHROPIC_API_KEY to enable AI review; SCHEMA_COMPASS_EMBEDDINGS for dense embeddings.
CMD ["python", "-m", "schema_compass.cli", "serve"]
