FROM python:3.11.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /dashboard
# Code is mounted from ./dashboard by the Compose files, so changes need no rebuild.
EXPOSE 8501
CMD ["streamlit", "run", "app.py"]
