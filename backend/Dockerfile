FROM python:3.12-slim

# Install system dependencies (build-essential, git, libpq)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python requirements. Some package index pages (e.g. xxhash, a langgraph
# dependency) are large; pip's 15 s default timeout fails on slow build networks.
ENV PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy backend code
COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
