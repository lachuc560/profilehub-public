-- A profile may run without a proxy, but only when its owner says so explicitly:
-- every launch then goes straight to the network, which the product previously
-- refused outright. The flag is recorded per profile and audited, so a direct
-- launch is a decision in the trail, not a default.
ALTER TABLE browser_profile
    ADD COLUMN IF NOT EXISTS allow_direct_egress boolean NOT NULL DEFAULT false;
