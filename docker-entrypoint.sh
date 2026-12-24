#!/bin/sh
# Start LibraryAssembler in a container: bring the database up to date, then serve (ADR 0004, ADR 0006).
set -eu

# Writes config.toml with every key spelled out the first time, and migrates the database.
libraryassembler init-db

# First start of this volume only. A container is reached from outside, so it has to listen on every interface;
# config.toml is where that is set (nothing overrides it), and the library writes it with 127.0.0.1. The marker keeps
# this from touching a file the household has edited since.
if [ ! -e /data/.container-configured ]; then
    sed -i 's/^host = .*/host = "0.0.0.0"/' /data/config.toml
    : > /data/.container-configured
fi

exec libraryassembler serve
