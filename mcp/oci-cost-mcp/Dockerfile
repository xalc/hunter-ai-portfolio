FROM python:3.12-slim

# 零依赖签名方案用 openssl dgst 做 RSA-SHA256，slim 镜像默认没有 openssl。
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# 运行用户由 compose 指定（需与挂载凭据文件的属主一致），此处不写死。
ENTRYPOINT ["hermes-oci-cost-mcp"]
