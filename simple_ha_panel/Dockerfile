FROM python:3.12.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data
COPY *.py *.html ./
ENV PANEL_DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1
EXPOSE 8099
COPY run.sh ./
COPY panel-nginx.conf ./
CMD ["sh", "/app/run.sh"]
