FROM python:3.12-slim
WORKDIR /srv
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install --no-cache-dir . && useradd --create-home agent && mkdir /data && chown agent /data
USER agent
ENV DATA_DIR=/data
EXPOSE 8000
CMD ["python", "-m", "app", "serve", "--host", "0.0.0.0"]
