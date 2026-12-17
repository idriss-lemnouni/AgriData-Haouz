# TimescaleDB compilée sur l'image PostGIS locale. Les deux images officielles partent de
# postgres:16-alpine ; la recette est celle de l'image timescale/timescaledb. Hypertables et géométries
# vivent ainsi dans une seule base, sans télécharger timescaledb-ha (plus de 1 Go).
FROM postgis/postgis:16-3.5-alpine
ARG TIMESCALEDB_VERSION=2.17.2
RUN set -eux; \
    apk add --no-cache --virtual .build-deps ca-certificates cmake coreutils dpkg dpkg-dev gcc krb5-dev \
        libc-dev make openssl-dev util-linux-dev wget; \
    mkdir /build; cd /build; \
    wget -qO- "https://github.com/timescale/timescaledb/archive/refs/tags/${TIMESCALEDB_VERSION}.tar.gz" | tar xz; \
    cd "timescaledb-${TIMESCALEDB_VERSION}"; \
    ./bootstrap -DCMAKE_BUILD_TYPE=Release -DREGRESS_CHECKS=OFF -DTAP_CHECKS=OFF -DWARNINGS_AS_ERRORS=OFF \
        -DGENERATE_DOWNGRADE_SCRIPT=OFF -DPROJECT_INSTALL_METHOD=docker; \
    cd build; make -j"$(nproc)" install; \
    cd /; rm -rf /build; apk del .build-deps; \
    sed -r -i "s/[#]*\s*(shared_preload_libraries)\s*=\s*'(.*)'/\1 = 'timescaledb,\2'/;s/,'/'/" \
        /usr/local/share/postgresql/postgresql.conf.sample
