-- Trang mở sẵn: http(s) pages a profile opens as tabs when it starts (after
-- the network gate and the preflight, beside the restored tabs).
ALTER TABLE browser_profile ADD COLUMN start_urls text[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(start_urls) <= 10);
COMMENT ON COLUMN browser_profile.start_urls IS 'pages opened as tabs at every start (http/https, no credentials, max 10)';
