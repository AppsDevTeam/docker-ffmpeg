# appsdevteam/ffmpeg - prevod videa jako sluzba vedle aplikace (server.py): aplikace ffmpeg ani spousteni procesu
# nepotrebuje a cizi video se zpracovava v kontejneru bez jejich dat a hesel.
ARG ALPINE_VERSION
FROM alpine:${ALPINE_VERSION}
RUN apk upgrade --no-cache && apk add --no-cache ffmpeg python3
COPY server.py /usr/local/bin/server.py
# /work = nahrane video a vysledek; 1777 kvuli libovolnemu UID z compose projektu
RUN mkdir /work && chmod 1777 /work
VOLUME /work
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD wget -qO /dev/null http://127.0.0.1:${PORT:-8080}/health
STOPSIGNAL SIGINT
CMD ["python3", "/usr/local/bin/server.py"]
