FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 VX_HOME=/var/lib/voxverify
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg espeak-ng unixodbc tdsodbc ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements*.txt ./
RUN python -m pip install --no-cache-dir "torch>=2.6,<3" --index-url https://download.pytorch.org/whl/cpu \
    && python -m pip install --no-cache-dir -r requirements-services.txt
COPY voxverify ./voxverify
RUN python -m voxverify check-runtime
COPY examples ./examples
RUN groupadd --system voxverify \
    && useradd --system --gid voxverify --home-dir /var/lib/voxverify voxverify \
    && install -d -o voxverify -g voxverify -m 0700 /var/lib/voxverify
USER voxverify
EXPOSE 8080
ENTRYPOINT ["python", "-m", "voxverify"]
CMD ["serve", "--host", "0.0.0.0"]
