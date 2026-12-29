FROM eclipse-temurin:17.0.13_11-jre-jammy AS java

FROM python:3.11.11-slim-bookworm
COPY --from=java /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH="/opt/java/openjdk/bin:${PATH}" PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /app
# Code is mounted from ./app by docker-compose.yml, so changes need no rebuild.
