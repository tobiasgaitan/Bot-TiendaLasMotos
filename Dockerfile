# [BOT-BUILD-FINANCIAL-PARITY-154V2] Offline parity gate (build-time).
# This stage never touches Firestore or the network: it runs the vendored
# snapshot + certified captures + Tier B golden vectors. It must pass before
# the runtime image can be produced.
FROM python:3.13-slim AS parity

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Same build toolchain as the runtime stage: `uv sync` may compile wheels and
# the S-TOON-Protocol git URL rewrite needs git.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic-dev \
    gcc \
    git \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock README.md ./
COPY S-TOON-Protocol ./S-TOON-Protocol

RUN mv ./S-TOON-Protocol/git_dir ./S-TOON-Protocol/.git
RUN git config --global url."/app/S-TOON-Protocol".insteadOf "https://github.com/azimuth-logic-research/S-TOON-Protocol.git"
RUN uv sync --frozen --no-install-project --no-dev

COPY ./app ./app
COPY ./infra ./infra

RUN uv sync --frozen --no-dev

# Dummy settings satisfy app.core.config validation; the gate replaces the
# config service with the offline snapshot, so no credentials are used.
ENV WHATSAPP_TOKEN=parity_dummy \
    PHONE_NUMBER_ID=0 \
    ADMIN_API_KEY=parity_dummy \
    WEBHOOK_VERIFY_TOKEN=parity_dummy \
    WHATSAPP_APP_SECRET=parity_dummy \
    GOOGLE_APPLICATION_CREDENTIALS=/tmp/parity-no-creds.json

RUN uv run --no-sync python infra/parity/parity_gate_154v2.py --fail-on-divergence \
    && touch /parity.ok

# Use Python 3.13 slim image for stability and smaller size
FROM python:3.13-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set working directory
WORKDIR /app

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libmagic-dev \
    gcc \
    git \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Copy uv lock files and metadata required by build system
COPY pyproject.toml uv.lock README.md ./
COPY S-TOON-Protocol ./S-TOON-Protocol

# Restore S-TOON-Protocol git repository metadata
RUN mv ./S-TOON-Protocol/git_dir ./S-TOON-Protocol/.git

# Configure git to use the local clone offline
RUN git config --global url."/app/S-TOON-Protocol".insteadOf "https://github.com/azimuth-logic-research/S-TOON-Protocol.git"

# Install dependencies using uv sync --frozen
RUN uv sync --frozen --no-install-project --no-dev

# Copy application code
COPY ./app ./app

# [BOT-BUILD-FINANCIAL-PARITY-154V2] Force the parity stage to run; the marker
# is inert at runtime. If the gate fails, the build fails here.
COPY --from=parity /parity.ok /app/.parity-ok

# Install project
RUN uv sync --frozen --no-dev

# Create non-root user for security
RUN useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app

# Switch to non-root user
USER appuser

# Expose port
EXPOSE 8080



# Run the application
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
