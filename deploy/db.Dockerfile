# PostgreSQL with Alpine's current fixes. gosu only serves to leave root, and this image never starts as root.
FROM postgres:16-alpine
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi; \
    sed -i "s,//cdn.alpinelinux,//dl-cdn.alpinelinux," /etc/apk/repositories; \
    apk upgrade --no-cache && apk add --no-cache openssl && rm /usr/local/bin/gosu
COPY --chmod=755 backup.sh /usr/local/bin/backup
USER postgres
