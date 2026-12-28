FROM python:3.12.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data
COPY *.py *.html ./
ENV PANEL_DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1
EXPOSE 8099
COPY run.sh ./
CMD ["sh", "/app/run.sh"]
