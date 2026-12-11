#!/bin/sh
psql -c "INSERT INTO ${TENANT}_audit_log SELECT * FROM staging_audit"
