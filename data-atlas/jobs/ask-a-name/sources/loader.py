# Loads QZR_DB from SR_LEDGER every night.
def load(conn):
    conn.execute("INSERT INTO qzr_db.accounts SELECT * FROM sr_ledger.accounts")
