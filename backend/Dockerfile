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

# Copy backend code (owned by root, so the application cannot modify itself)
COPY . .

# Run as an unprivileged user. A mounted GitHub App private key must be readable by this
# uid (for example `chown 10001 key.pem && chmod 400 key.pem` on a Linux host), or build
# with --build-arg APP_UID=<uid that can read it>.
ARG APP_UID=10001
RUN useradd --create-home --uid "${APP_UID}" --user-group --shell /usr/sbin/nologin codelens
USER codelens

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
