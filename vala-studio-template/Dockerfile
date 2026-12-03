FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.115.12 "uvicorn[standard]==0.34.2" httpx==0.28.1
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm git curl ca-certificates && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code && npm cache clean --force
ENV CLAUDE_CONFIG_DIR=/data/claude
WORKDIR /app
COPY server.py engine.py ./
COPY static ./static
ENV HF_HOME=/data/models/huggingface
EXPOSE 7860
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "7860"]
