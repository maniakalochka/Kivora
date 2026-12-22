FROM ghcr.io/openbao/openbao:2.7.4@sha256:6e7c059d654591ae0bc342e9d86d7f8e8c63ecc3353d1b7ea9087da302969908 AS openbao
FROM postgres:18-alpine
COPY --from=openbao /usr/bin/bao /usr/local/bin/bao
COPY --chmod=755 bootstrap.sh /usr/local/bin/bootstrap
COPY --chmod=644 roles.sh /docker-entrypoint-initdb.d/roles.sh
ENTRYPOINT ["bootstrap"]
CMD ["postgres"]
