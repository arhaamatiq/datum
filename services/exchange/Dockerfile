FROM golang:1.24-alpine AS builder
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 GOOS=linux go build -o /out/exchange ./cmd/exchange

FROM alpine:3.21
RUN apk add --no-cache ca-certificates wget
COPY --from=builder /out/exchange /usr/local/bin/exchange
EXPOSE 8090 50061
ENTRYPOINT ["/usr/local/bin/exchange"]
