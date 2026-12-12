# syntax=docker/dockerfile:1
# Patch-level Go pin; base image and apt security updates are refreshed deliberately.
ARG GO_IMAGE=golang:1.27.5
ARG MEDIA_IMAGE=debian:trixie-slim
FROM ${GO_IMAGE} AS toolchain
FROM ${MEDIA_IMAGE} AS media-base
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates ffmpeg fontconfig fonts-noto-core \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

FROM media-base AS dev
COPY --from=toolchain /usr/local/go /usr/local/go
ENV PATH=/usr/local/go/bin:$PATH GOTOOLCHAIN=local CGO_ENABLED=0 \
    GOPATH=/cache/go GOCACHE=/cache/build HOME=/cache/home
WORKDIR /app
CMD ["go", "test", "./..."]

FROM dev AS build
WORKDIR /src
COPY go.mod ./
# Future Go modules must add go.sum to this dependency layer and run go mod download.
COPY cmd/ ./cmd/
COPY internal/ ./internal/
COPY config/ ./config/
COPY examples/ ./examples/
RUN --mount=type=cache,target=/cache/go --mount=type=cache,target=/cache/build \
    go test ./... && go build -trimpath -ldflags="-s -w" -o /out/reelstudio ./cmd/reelstudio

FROM media-base AS runtime
COPY --from=build /out/reelstudio /usr/local/bin/reelstudio
ENV HOME=/tmp
WORKDIR /app
USER 1000:1000
ENTRYPOINT ["reelstudio"]
CMD ["doctor"]
