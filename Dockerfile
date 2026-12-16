# The delivery harness as a container for the Sim Hours sandbox (linux/amd64).
# Serves the front door on $PORT; models through SIMHOURS_MODEL_*; product repos pushed to SIMHOURS_GIT_REMOTE;
# working files in SIMHOURS_WORKDIR. The apps it builds run as processes inside this same container.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /harness
COPY pyproject.toml ./
RUN pip install --no-cache-dir "httpx>=0.27" "starlette>=0.37" "uvicorn>=0.30" "pyyaml>=6" tzdata
COPY factory ./factory
COPY templates ./templates
COPY checks ./checks
COPY sim ./sim
ENV PORT=8080 PYTHONUNBUFFERED=1 HARNESS_RECORDS=/harness/records
RUN mkdir -p /harness/records && git config --global init.defaultBranch main && git config --global --add safe.directory '*'
EXPOSE 8080
ENTRYPOINT ["python", "-m", "factory.server"]
