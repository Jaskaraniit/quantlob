# QUANTLOB, public and read-only: compiles the engine, runs the tests that need no exchange data, makes the synthetic market and the site.
FROM python:3.13-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends g++ make && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ARG COMMIT=unknown
ENV PYTHONPATH=python OMP_NUM_THREADS=1
RUN make -j2 \
 && mkdir -p build && printf '{"commit": "%s"}' "$COMMIT" > build/build.json \
 && python -m quantlob demo --no-serve > /dev/null \
 && python -m pytest -q -p no:cacheprovider tests/test_book.py tests/test_queue.py tests/test_equivalence.py tests/test_pnl.py tests/test_latency_inventory.py tests/test_public.py tests/test_safety.py \
 && python scripts/build_site.py --out build/site \
 && rm -rf build/*.o build/bench tests/__pycache__

FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 && rm -rf /var/lib/apt/lists/* && useradd --system --uid 10001 --home /app quantlob
WORKDIR /app
COPY --from=build /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=build --chown=quantlob /app /app
ENV PYTHONPATH=python PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 PORT=8080
USER quantlob
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import os, urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=4).read()"
ENTRYPOINT ["docker/entrypoint.sh"]
