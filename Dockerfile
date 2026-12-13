# tunevault: CLI and web dashboard with ffmpeg and Deno included.
#
#   docker run -p 8800:8800 -v ./music:/music -v ./config:/config ghcr.io/f00d4tehg0dz/tunevault
#
# Then open http://localhost:8800. Any CLI command works too:
#   docker run --rm -v ./music:/music -v ./config:/config ghcr.io/f00d4tehg0dz/tunevault get <link>

ARG PYTHON_VERSION=3.13

FROM python:${PYTHON_VERSION}-slim AS build
WORKDIR /src
RUN pip install --no-cache-dir build
COPY pyproject.toml README.md LICENSE ./
COPY tunevault ./tunevault
RUN python -m build --wheel --outdir /dist

FROM denoland/deno:bin AS deno

FROM python:${PYTHON_VERSION}-slim
ARG VERSION=dev
LABEL org.opencontainers.image.title="tunevault" \
      org.opencontainers.image.description="Download Spotify, YouTube and YouTube Music playlists, likes and history as tagged audio files. CLI and web dashboard." \
      org.opencontainers.image.source="https://github.com/f00d4tehg0dz/tunevault" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/*
COPY --from=deno /deno /usr/local/bin/deno
COPY --from=build /dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl

# Settings, cookies and the Spotify token live in /config; music goes to /music.
ENV XDG_CONFIG_HOME=/config \
    XDG_DATA_HOME=/config/data \
    XDG_CACHE_HOME=/tmp/cache \
    TUNEVAULT_OUTPUT_DIR=/music \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 1000 tunevault \
 && mkdir -p /music /config \
 && chown tunevault:tunevault /music /config
USER tunevault
WORKDIR /music
VOLUME ["/music", "/config"]
EXPOSE 8800

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8800/api/status', timeout=4)" || exit 1

ENTRYPOINT ["tunevault"]
CMD ["web", "--host", "0.0.0.0", "--no-browser"]
