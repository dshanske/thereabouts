# Thereabouts: a small venue server.
#
#   docker build -t thereabouts .
#   docker run -d -p 127.0.0.1:3040:8080 -v /path/to/venues:/data:ro -e THEREABOUTS_KEYS=... thereabouts
#
# With users and rate limits: mount a folder writable by uid 65534 (nobody) and set
# THEREABOUTS_USERS=/config/users.json; the web page is at http://HOST:3040/.
#
# Only the Python standard library: no packages to install.
FROM python:3.13-slim

COPY thereabouts /app/thereabouts
WORKDIR /app
USER nobody
ENV THEREABOUTS_DATA=/data THEREABOUTS_LISTEN=0.0.0.0:8080 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"
CMD ["python", "-m", "thereabouts"]
