FROM python:3.11-slim

WORKDIR /app

# System deps: git for cloning PageIndex, plus doc-conversion tools
RUN apt-get update && apt-get install -y \
    git curl \
    && rm -rf /var/lib/apt/lists/*

# ── Clone PageIndex ──────────────────────────────────────────────────────────
RUN git clone --depth 1 https://github.com/VectifyAI/PageIndex /app/PageIndex

# Patch 1: make tiktoken fall back to cl100k_base for unknown model names (e.g. "mistral")
COPY patch_tiktoken.py /tmp/patch_tiktoken.py
RUN python3 /tmp/patch_tiktoken.py

# Patch 2: replace hardcoded OpenAI model names — llama.cpp ignores the model
# field in requests, so any string works; phi3.5 triggers tiktoken's fallback
RUN find /app/PageIndex -name "*.py" -exec \
    sed -i "s/gpt-4o-2024-11-20/mistral/g; s/gpt-4o/mistral/g; s/gpt-3.5-turbo/mistral/g" {} \;

# Install PageIndex deps
RUN pip install --no-cache-dir -r /app/PageIndex/requirements.txt

# ── Our service ──────────────────────────────────────────────────────────────
COPY requirements.txt /app/service/requirements.txt
RUN pip install --no-cache-dir -r /app/service/requirements.txt

COPY . /app/service/
WORKDIR /app/service

# Results folder so PageIndex can write its output
RUN mkdir -p /app/PageIndex/results

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
