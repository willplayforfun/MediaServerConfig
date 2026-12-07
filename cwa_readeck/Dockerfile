# fetch.py is mounted by compose.yml, so a change to it needs no rebuild.
FROM python:3.13.18-alpine3.24

RUN pip install --no-cache-dir pypdf==7.3.0

CMD ["python3", "/fetch.py"]
