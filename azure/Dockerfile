# azure/Dockerfile 

# ── builder stage: install Python deps ────────────────────────────────────────
# Use an official Python runtime as a base image
FROM python:3.12-slim AS builder

# Set the working directory inside the container
WORKDIR /app

# Copy requirements file, unstall and upgrade pip and install dependencies
COPY requirements.lock.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip && \
    pip install -r requirements.lock.txt

# ── final stage: copy runtime bits ───────────────────────────────────────────
FROM python:3.12-slim
WORKDIR /app

# 1) copy in just the installed packages AND the CLI scripts
COPY --from=builder /usr/local/lib/python3.12/site-packages \
                    /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# 2) copy & normalize your entrypoint, and chmod in one go
COPY entrypoint.sh .
RUN sed -i 's/\r$//' entrypoint.sh \
    && chmod +x entrypoint.sh

# 3) copy your application code
COPY . .

# Fail the build, not the running app, if the ML libraries don't import
RUN python -c "from sentence_transformers import SentenceTransformer"

# 4) expose Streamlit port
EXPOSE 8501

# 5) always run your entrypoint on container start
ENTRYPOINT ["bash", "/app/entrypoint.sh"]
