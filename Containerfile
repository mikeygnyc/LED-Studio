# LED Studio and the Remote for Apple container. See INSTALL-APPLE-CONTAINER.md.
# Run the server as a non-root user on the Python version specified below.
FROM python:alpine

COPY led-studio/requirements.txt /tmp/requirements.txt
RUN apk upgrade --no-cache \
 && apk add --no-cache tzdata \
 && python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt \
 && rm -f /tmp/requirements.txt \
 && python -m pip uninstall -y --root-user-action=ignore pip \
 && rm -rf /usr/local/lib/python3*/ensurepip /root/.cache \
 && addgroup -g 10001 led && adduser -D -H -u 10001 -G led led

# LED Studio stores data in JSON files.
# Omit the SQLite extension and its library. Keep the other Python dependencies.
RUN set -eu; \
    deps="$(apk info -R .python-rundeps | tr ' ' '\n' | grep '^so:' | grep -v '^so:libsqlite3\.')"; \
    test -n "$deps"; \
    apk add --no-network --virtual .led-runtime $deps; \
    apk del --no-network .python-rundeps; \
    rm -rf /usr/local/lib/python3*/sqlite3 /usr/local/lib/python3*/lib-dynload/_sqlite3*.so; \
    if apk info -e sqlite-libs; then exit 1; fi; \
    python -c "import bz2, ctypes, hashlib, http.server, json, lzma, ssl, zipfile; from ttls.client import Twinkly"

COPY led-studio/ /app/
COPY docker/start.py /start.py

# Link /app/studio/my-effects to /data before startup so /app can stay read-only.
RUN mv /app/studio/my-effects /app/studio/bundled-effects \
 && rm -f /app/install.sh \
 && ln -s /data/my-effects /app/studio/my-effects \
 && mkdir -p /data && chown led:led /data

ENV LED_STUDIO_DATA=/data \
    LED_STUDIO_CONFIG=/data/config.json \
    LED_STUDIO_LAYOUT=/data/layout.json \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# 8080 serves Studio and the Remote. 8443 serves the secure Remote for camera access.
EXPOSE 8080 8443
USER 10001:10001
STOPSIGNAL SIGINT
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["python", "/start.py", "--healthy"]
ENTRYPOINT ["python", "/start.py"]
