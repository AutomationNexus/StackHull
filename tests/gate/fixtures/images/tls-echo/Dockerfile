FROM docker.io/library/python:3.13-alpine@sha256:2d9aefe2fef018a7eb2c13064c89c71929800fd2e5dccdbf52ea5da5bb8d929a
# VARIANT: good | bad | good2 (see server.py). Test-only image for the M3 gate.
ARG VARIANT=good
ENV VARIANT=${VARIANT}
COPY server.py /app/server.py
USER 911:911
CMD ["python", "-u", "/app/server.py"]
