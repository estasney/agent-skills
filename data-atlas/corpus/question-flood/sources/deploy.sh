#!/bin/sh
psql -c "SELECT * FROM ${TENANT}_orders"
