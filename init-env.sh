#!/bin/sh
set -eu
umask 077
set -C
sed -e "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" \
    -e "s/^JWT_SECRET=$/JWT_SECRET=$(openssl rand -hex 32)/" \
    -e "s/^WEBHOOK_SECRET=$/WEBHOOK_SECRET=$(openssl rand -hex 32)/" \
    .env.example > .env
