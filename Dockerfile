# MemTrellis HTTP service. Models are NOT included: point it at OpenAI-compatible endpoints, or run it offline.
FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY docker/constraints.txt ./
RUN pip wheel --no-cache-dir --wheel-dir /wheels -c constraints.txt ".[server,fast]"

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MEMTRELLIS_HOST=0.0.0.0 MEMTRELLIS_PORT=8000 MEMTRELLIS_DB=/data/memory.db
RUN groupadd --system --gid 10001 memtrellis \
 && useradd --system --uid 10001 --gid memtrellis --no-create-home memtrellis \
 && mkdir /data && chown memtrellis:memtrellis /data && chmod 700 /data
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links /wheels "memtrellis[server,fast]" && rm -rf /wheels
USER memtrellis
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["python", "-m", "agent_memory.server"]
