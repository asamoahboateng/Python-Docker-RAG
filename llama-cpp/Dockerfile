FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake curl \
    && rm -rf /var/lib/apt/lists/*

# Build llama-cpp-python with CPU support (includes OpenAI-compatible server)
RUN pip install --no-cache-dir "llama-cpp-python[server]"

RUN mkdir -p /models /config

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8080

ENTRYPOINT ["/entrypoint.sh"]
