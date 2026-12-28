# LED Studio and the Remote in Docker. See INSTALL-DOCKER.md.
FROM python:3.12-alpine

# Update the base image packages, install the Python dependencies, and remove pip.
# Install time zone data for timers that use TZ.
COPY led-studio/requirements.txt /tmp/requirements.txt
RUN apk upgrade --no-cache \
 && apk add --no-cache tzdata \
 && (python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt \
     || (apk add --no-cache --virtual .ttls-build build-base \
         && python -m pip install --no-cache-dir -r /tmp/requirements.txt \
         && apk del .ttls-build)) \
 && rm -f /tmp/requirements.txt \
 && python -m pip uninstall -y --root-user-action=ignore pip \
 && rm -rf /usr/local/lib/python3*/ensurepip /root/.cache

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

# Keep bundled effects in a separate folder.
# start.py copies them to the persistent data folder with the user effects.
RUN mv /app/studio/my-effects /app/studio/bundled-effects && rm -f /app/install.sh

# Store the device configuration, effects, scenes, settings, and logs in /data.
ENV LED_STUDIO_DATA=/data \
    LED_STUDIO_CONFIG=/data/config.json \
    LED_STUDIO_LAYOUT=/data/layout.json \
    PYTHONUNBUFFERED=1
VOLUME /data
# 8080 serves Studio and the Remote. 8443 serves the secure Remote for camera access.
EXPOSE 8080 8443

# Use this signal for a clean shutdown, also when Python is the first process in the container.
STOPSIGNAL SIGINT
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["python", "/start.py", "--healthy"]
ENTRYPOINT ["python", "/start.py"]
